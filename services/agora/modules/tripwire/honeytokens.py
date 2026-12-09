"""Honeytokens: decoy credentials that look real and must never be used. Presenting one is a high-confidence
signal of a leak or intrusion. Only a SHA-256 of each decoy is stored; the secret is shown once at minting.

Responses are deterministic and reversible (no LLM, no bans, no deletes, no firewall changes): record the hit,
alert admins, revoke the presenting agent if attributable and the owning module exposes a revoke function,
and (AGORA_TRIPWIRE_AUTOFREEZE, default on) turn on the "agent_grants" and "exports" kill switches.

Repeats are bounded: further presentations of the same decoy within DEDUPE_WINDOW of its latest full hit only bump
that hit's counter (no new row, event, admin notification or freeze). A switch an operator turned off after the decoy's
first hit is never re-frozen by that decoy (the operator has already triaged it).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.config import get_settings
from agora.core.ids import utcnow

from . import switches
from .models import TripwireHit, TripwireHoneytoken, TripwireSwitch

log = logging.getLogger("agora.tripwire")

KINDS = ("agent_token", "api_key", "s3_key", "ssh_key", "webhook_secret")
SSH_HEADER = "-----BEGIN OPENSSH PRIVATE KEY-----"
# Shapes worth a database lookup. Anything else (JWTs, dev tokens, garbage) is not a decoy: no DB work.
DECOY_PREFIXES = ("agt_", "agk_", "AKIA", "whsec_", SSH_HEADER)
MAX_TOKEN_LEN = 8192
AUTOFREEZE_ENV = "AGORA_TRIPWIRE_AUTOFREEZE"
FREEZE_ON_HIT = ("agent_grants", "exports", "agents")  # agents also stops third-party bot webhooks (N15)
DEDUPE_WINDOW = timedelta(minutes=10)
MAX_EXTRA_AGENTS = 20
_B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def _hash(lookup: str) -> str:
    return hashlib.sha256(lookup.encode()).hexdigest()


def _normalize(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith(SSH_HEADER):
        return "".join(raw.split())  # whitespace/line breaks differ between copies of a key file
    return raw


def _ssh_key() -> tuple[str, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                             serialization.NoEncryption()).decode()
    pub = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
    return priv, pub


def _generate(kind: str) -> tuple[str, dict[str, str]]:
    """-> (lookup string that gets hashed, payload shown to the admin once)."""
    if kind == "agent_token":  # same shape as byoagent.service.issue_token
        tok = "agt_" + secrets.token_urlsafe(32)
        return tok, {"token": tok}
    if kind == "api_key":
        tok = "agk_" + secrets.token_urlsafe(32)
        return tok, {"token": tok}
    if kind == "webhook_secret":
        tok = "whsec_" + base64.b64encode(secrets.token_bytes(24)).decode()
        return tok, {"token": tok}
    if kind == "s3_key":
        key_id = "AKIA" + "".join(secrets.choice(_B32) for _ in range(16))
        secret = base64.b64encode(secrets.token_bytes(30)).decode()[:40]
        return key_id, {"access_key_id": key_id, "secret_access_key": secret}
    if kind == "ssh_key":
        priv, pub = _ssh_key()
        return _normalize(priv), {"private_key": priv, "public_key": pub + " backup@agora-db"}
    raise ValueError(f"unknown honeytoken kind {kind!r}; known: {', '.join(KINDS)}")


def mint(db: Session, kind: str, placement: str, actor_id: str) -> tuple[TripwireHoneytoken, dict[str, str]]:
    lookup, payload = _generate(kind)
    row = TripwireHoneytoken(kind=kind, token_hash=_hash(lookup), prefix=lookup[:12], placement=placement[:200],
                             created_by=actor_id[:64])
    db.add(row)
    db.flush()
    events.publish(db, "tripwire.honeytoken_minted", {"honeytoken_id": row.id, "kind": kind, "placement": row.placement,
                                                      "actor_id": actor_id})
    return row, payload


def looks_like_decoy(raw: str | None) -> bool:
    return bool(raw) and len(raw) <= MAX_TOKEN_LEN and raw.strip().startswith(DECOY_PREFIXES)  # type: ignore[union-attr]


def _ip_parts(ip: str | None) -> tuple[str, str]:
    if not ip:
        return "", ""
    key = hashlib.sha256(("agora-tripwire-ip:" + get_settings().internal_webhook_secret).encode()).digest()
    digest = hmac.new(key, ip.encode(), hashlib.sha256).hexdigest()[:32]
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return "", digest
    bits = 24 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{addr}/{bits}", strict=False)), digest


def _autofreeze_enabled() -> bool:
    return os.environ.get(AUTOFREEZE_ENV, "1").strip().lower() not in ("0", "false", "no", "off")


def _revoke_agent(db: Session, agent_id: str) -> dict[str, Any]:
    """Revoke the presenting agent if byoagent exposes a revoke function in its api; else recommend it."""
    try:
        from agora.modules.byoagent import api as byo
    except ImportError:
        return {"agent_id": agent_id, "revoked": False, "recommendation": "revoke this agent (byoagent missing)"}
    fn = getattr(byo, "revoke_agent", None)
    if fn is None:
        return {"agent_id": agent_id, "revoked": False,
                "recommendation": "revoke this agent: byoagent.api has no revoke_agent(db, agent_id) yet"}
    try:
        with db.begin_nested():  # a failed revoke must not undo the hit record
            done = fn(db, agent_id, "honeytoken presented (tripwire)", "tripwire")
        if done is False:
            return {"agent_id": agent_id, "revoked": False, "recommendation": "no such BYO agent; identify the presenter by hand"}
        return {"agent_id": agent_id, "revoked": True}
    except Exception:  # the alert must still go out
        log.exception("tripwire: revoking agent %s failed", agent_id)
        return {"agent_id": agent_id, "revoked": False, "recommendation": "revoke failed; revoke this agent by hand"}


def _respond(db: Session, token: TripwireHoneytoken, ctx: dict[str, Any]) -> dict[str, Any]:
    response: dict[str, Any] = {"recommendations": []}
    if ctx.get("agent_id"):
        response["agent"] = _revoke_agent(db, str(ctx["agent_id"]))
    if ctx.get("user_id"):
        response["recommendations"].append(
            f"end all sessions of user {ctx['user_id']} in Keycloak and review their recent activity")
    response["recommendations"].append("find and rotate whatever store held this decoy: " + (token.placement or "?"))
    frozen: list[str] = []
    if _autofreeze_enabled():
        first = _aware(db.execute(select(TripwireHit.created_at).where(TripwireHit.honeytoken_id == token.id)
                                  .order_by(TripwireHit.created_at.asc()).limit(1)).scalar_one_or_none())
        for name in FREEZE_ON_HIT:
            if switches.switch_on(db, name):
                continue
            sw = db.execute(select(TripwireSwitch).where(TripwireSwitch.name == name)).scalar_one_or_none()
            if sw is not None and first is not None and sw.set_at is not None and _aware(sw.set_at) >= first:
                response["recommendations"].append(f"'{name}' was turned off by {sw.set_by or '?'} after this decoy's "
                                                   "first hit; not re-frozen")
                continue
            switches.set_switch(db, name, True, f"auto: honeytoken {token.id} ({token.placement}) presented", "tripwire")
            frozen.append(name)
    response["frozen"] = frozen
    return response


def check_presented_token(db: Session, raw_token: str | None, context: dict[str, Any] | None = None) -> bool:
    """True if `raw_token` is a honeytoken (the hit is then recorded and responded to). Cheap for anything that is
    not shaped like a decoy. Callers must still reject the token as invalid."""
    if not looks_like_decoy(raw_token):
        return False
    lookup = _normalize(raw_token or "")
    digest = _hash(lookup)
    row = db.execute(select(TripwireHoneytoken).where(TripwireHoneytoken.prefix == lookup[:12],
                                                      TripwireHoneytoken.token_hash == digest)).scalar_one_or_none()
    if row is None or not row.active or not hmac.compare_digest(row.token_hash, digest):
        return False
    ctx = context or {}
    if _absorb_repeat(db, row, ctx):
        return True
    ip_prefix, ip_hash = _ip_parts(ctx.get("ip"))
    hit = TripwireHit(source="honeytoken", honeytoken_id=row.id, placement=row.placement, ip_prefix=ip_prefix,
                      ip_hash=ip_hash, path=str(ctx.get("path") or "")[:300],
                      user_agent=str(ctx.get("user_agent") or "")[:300], actor_user_id=ctx.get("user_id"))
    db.add(hit)
    db.flush()
    hit.response = _respond(db, row, ctx)
    db.flush()
    payload = {"hit_id": hit.id, "honeytoken_id": row.id, "kind": row.kind, "placement": row.placement,
               "path": hit.path, "ip_prefix": ip_prefix, "frozen": hit.response.get("frozen", [])}
    events.publish(db, "tripwire.hit", payload)
    switches.notify_admins(db, "tripwire.hit", f"Honeytoken presented: {row.kind} at '{row.placement}'",
                           "A decoy credential was used. Treat as a live incident; see docs/security/INCIDENT_PLAYBOOK.md.",
                           {**payload, "priority": "high"})
    log.warning("tripwire hit %s on honeytoken %s (%s)", hit.id, row.id, row.placement)
    return True


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=utcnow().tzinfo) if dt is not None and dt.tzinfo is None else dt


def _absorb_repeat(db: Session, token: TripwireHoneytoken, ctx: dict[str, Any]) -> bool:
    """Fold a presentation into this decoy's latest hit if that hit is recent: bump a counter instead of writing a new
    hit, event, admin notification and freeze each time (a leaked decoy in a retry loop must not flood anything).
    A newly attributable agent is still revoked (bounded by MAX_EXTRA_AGENTS)."""
    last = db.execute(select(TripwireHit).where(TripwireHit.honeytoken_id == token.id)
                      .order_by(TripwireHit.created_at.desc()).limit(1)).scalar_one_or_none()
    if last is None or _aware(last.created_at) < utcnow() - DEDUPE_WINDOW:
        return False
    resp = dict(last.response or {})
    resp["repeats"] = int(resp.get("repeats", 0)) + 1
    resp["last_seen"] = utcnow().isoformat()
    agent_id = str(ctx.get("agent_id") or "")
    extra = list(resp.get("more_agents") or [])
    known = {str((resp.get("agent") or {}).get("agent_id") or "")} | {str(a.get("agent_id")) for a in extra}
    if agent_id and agent_id not in known and len(extra) < MAX_EXTRA_AGENTS:
        extra.append(_revoke_agent(db, agent_id))
        resp["more_agents"] = extra
    last.response = resp  # reassign: JSON columns are not mutation-tracked
    db.flush()
    log.info("tripwire: repeat presentation of honeytoken %s folded into hit %s", token.id, last.id)
    return True
