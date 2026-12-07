"""If We Vanish: a small AI company deposits its model under seal so customers with active licences receive it if
the company closes. No money is held.

Triggers (each opens a challenge window in which the company can prove it is alive):
- dissolution evidence declared by a release agent or a beneficiary;
- missed heartbeat for `heartbeat_days` (`check_heartbeats(db, now)` job);
- breach declared by the named arbiter.
After the window the release agents approve the key seal (k of n, `seal` release policy `k_of_n`); once released,
beneficiaries with an active licence can fetch the key.
"""
from __future__ import annotations

import base64
import binascii
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow

from .models import IwvBeneficiary, IwvDeposit, IwvVersion

log = logging.getLogger("agora.ifwevanish")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
TRIGGERS = ("dissolution", "missed_heartbeat", "breach")


def _seal():
    from agora.modules.seal import api as seal

    return seal


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else (dt if dt.tzinfo else dt.replace(tzinfo=UTC))


def _key(key_b64: str) -> bytes:
    try:
        raw = base64.b64decode(key_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BadRequest("key must be base64") from exc
    if not 16 <= len(raw) <= 4096:
        raise BadRequest("key must be 16..4096 bytes")
    return raw


def _log(d: IwvDeposit, action: str, by: str | None, **data: Any) -> None:
    d.history = [*(d.history or []), {"action": action, "by": by, "at": utcnow().isoformat(), **data}]


def _seal_key(db: Session, d: IwvDeposit, key_b64: str) -> str:
    return _seal().seal_payload(db, d.company_id, _key(key_b64), "ifwevanish_key", {"deposit_id": d.id},
                                store_ciphertext=True,
                                release_policy={"type": "k_of_n", "approvers": list(d.release_agents), "k": d.k})["seal_id"]


def create_deposit(db: Session, company_id: str, title: str, artifact_sha256: str, key_b64: str,
                   ciphertext_location: dict, release_agents: list[str], k: int, arbiter_id: str | None = None,
                   heartbeat_days: int = 30, challenge_days: int = 14) -> IwvDeposit:
    sha = (artifact_sha256 or "").lower()
    if not HEX64.match(sha):
        raise BadRequest("artifact_sha256 must be a SHA-256 hex digest")
    agents = list(dict.fromkeys(release_agents))
    if company_id in agents:
        raise BadRequest("the company cannot be its own release agent")
    if len(agents) < 2 or not 2 <= k <= len(agents):
        raise BadRequest("need at least 2 release agents and 2 <= k <= number of agents")
    if arbiter_id == company_id:
        raise BadRequest("the company cannot be the arbiter")
    if heartbeat_days < 1 or challenge_days < 1:
        raise BadRequest("heartbeat and challenge periods must be at least one day")
    d = IwvDeposit(company_id=company_id, title=title[:200], artifact_sha256=sha,
                   ciphertext_location=dict(ciphertext_location or {}), release_agents=agents, k=k,
                   arbiter_id=arbiter_id, heartbeat_days=heartbeat_days, challenge_days=challenge_days,
                   last_heartbeat_at=utcnow(), history=[])
    db.add(d)
    db.flush()
    d.artifact_seal_id = _seal().seal_hash(db, company_id, sha, "ifwevanish_artifact", {"deposit_id": d.id})["seal_id"]
    d.key_seal_id = _seal_key(db, d, key_b64)
    db.add(IwvVersion(deposit_id=d.id, version=1, sha256=sha, seal_id=d.artifact_seal_id, note="initial deposit"))
    _log(d, "deposited", company_id)
    for uid in agents:
        _notify(db, uid, "You were named a release agent for a sealed deposit", d)
    _emit(db, d, "deposited")
    return d


def get_deposit(db: Session, deposit_id: str, user_id: str | None = None) -> IwvDeposit:
    d = db.get(IwvDeposit, deposit_id)
    if d is None or (user_id is not None and role_of(db, d, user_id) is None):
        raise NotFound("deposit not found")
    return d


def role_of(db: Session, d: IwvDeposit, user_id: str) -> str | None:
    if user_id == d.company_id:
        return "company"
    if user_id in (d.release_agents or []):
        return "agent"
    if user_id == d.arbiter_id:
        return "arbiter"
    if _beneficiary(db, d, user_id) is not None:
        return "beneficiary"
    return None


def _beneficiary(db: Session, d: IwvDeposit, user_id: str) -> IwvBeneficiary | None:
    return db.execute(select(IwvBeneficiary).where(IwvBeneficiary.deposit_id == d.id,
                                                   IwvBeneficiary.user_id == user_id)).scalar_one_or_none()


def add_beneficiary(db: Session, deposit_id: str, company_id: str, user_id: str, licence_ref: str = "",
                    active_until: datetime | None = None) -> IwvBeneficiary:
    d = get_deposit(db, deposit_id, company_id)
    if company_id != d.company_id:
        raise Forbidden("only the company manages beneficiaries")
    b = _beneficiary(db, d, user_id)
    if b is None:
        b = IwvBeneficiary(deposit_id=d.id, user_id=user_id)
        db.add(b)
    b.licence_ref, b.active_until, b.active = licence_ref[:200], _aware(active_until), True
    db.flush()
    _log(d, "beneficiary_set", company_id, user_id=user_id)
    return b


def end_licence(db: Session, deposit_id: str, company_id: str, user_id: str) -> None:
    d = get_deposit(db, deposit_id, company_id)
    if company_id != d.company_id:
        raise Forbidden("only the company manages beneficiaries")
    if d.state != "active":
        raise Conflict("beneficiaries are frozen once a release is pending")
    b = _beneficiary(db, d, user_id)
    if b:
        b.active = False
        _log(d, "licence_ended", company_id, user_id=user_id)


def heartbeat(db: Session, deposit_id: str, company_id: str, sha256: str | None = None, key_b64: str | None = None,
              ciphertext_location: dict | None = None, note: str = "") -> IwvDeposit:
    """The company proves it is alive and (optionally) that the deposit is current (new version hash).
    During a challenge window this cancels a dissolution or missed-heartbeat trigger."""
    d = get_deposit(db, deposit_id, company_id)
    if company_id != d.company_id:
        raise Forbidden("only the company sends heartbeats")
    if d.state in ("released", "cancelled"):
        raise Conflict(f"deposit is {d.state}")
    if d.state == "releasable":
        raise Conflict("the challenge window has closed")
    if sha256 and sha256.lower() != d.artifact_sha256:
        sha = sha256.lower()
        if not HEX64.match(sha):
            raise BadRequest("sha256 must be a SHA-256 hex digest")
        if not key_b64:
            raise BadRequest("a new version needs its key re-sealed (key_b64)")
        _key(key_b64)
        d.version += 1
        d.artifact_sha256 = sha
        d.artifact_seal_id = _seal().seal_hash(db, company_id, sha, "ifwevanish_artifact",
                                               {"deposit_id": d.id, "version": d.version})["seal_id"]
        d.key_seal_id = _seal_key(db, d, key_b64)
        if ciphertext_location:
            d.ciphertext_location = dict(ciphertext_location)
        db.add(IwvVersion(deposit_id=d.id, version=d.version, sha256=sha, seal_id=d.artifact_seal_id,
                          note=note[:500]))
    d.last_heartbeat_at = utcnow()
    if d.state == "release_pending":
        if d.trigger.get("kind") == "breach":
            raise Conflict("a breach declared by the arbiter is answered to the arbiter, not by a heartbeat")
        _log(d, "challenge_upheld", company_id, trigger=d.trigger.get("kind"))
        d.state, d.trigger, d.challenge_until = "active", {}, None
        _emit(db, d, "challenge_upheld")
    _log(d, "heartbeat", company_id, version=d.version)
    db.flush()
    return d


def _open_trigger(db: Session, d: IwvDeposit, kind: str, by: str | None, evidence: str, now: datetime) -> IwvDeposit:
    if d.state == "release_pending":
        return d
    if d.state != "active":
        raise Conflict(f"deposit is {d.state}")
    d.state = "release_pending"
    d.trigger = {"kind": kind, "by": by, "evidence": evidence[:2000], "at": now.isoformat()}
    d.challenge_until = now + timedelta(days=d.challenge_days)
    _log(d, "trigger", by, kind=kind)
    for uid in [d.company_id, *d.release_agents]:
        _notify(db, uid, "A release trigger was declared: the company can respond during the challenge window", d)
    _emit(db, d, "release_pending")
    db.flush()
    return d


def declare_dissolution(db: Session, deposit_id: str, user_id: str, evidence: str) -> IwvDeposit:
    d = get_deposit(db, deposit_id, user_id)
    if role_of(db, d, user_id) not in ("agent", "beneficiary"):
        raise Forbidden("only a release agent or a beneficiary can declare dissolution")
    if not evidence.strip():
        raise BadRequest("evidence is required (e.g. registry notice of dissolution)")
    return _open_trigger(db, d, "dissolution", user_id, evidence, utcnow())


def declare_breach(db: Session, deposit_id: str, user_id: str, evidence: str) -> IwvDeposit:
    d = get_deposit(db, deposit_id, user_id)
    if user_id != d.arbiter_id:
        raise Forbidden("only the named arbiter can declare a breach")
    return _open_trigger(db, d, "breach", user_id, evidence, utcnow())


def withdraw_breach(db: Session, deposit_id: str, user_id: str) -> IwvDeposit:
    d = get_deposit(db, deposit_id, user_id)
    if user_id != d.arbiter_id or d.state != "release_pending" or d.trigger.get("kind") != "breach":
        raise Forbidden("only the arbiter can withdraw their pending breach declaration")
    d.state, d.trigger, d.challenge_until = "active", {}, None
    _log(d, "breach_withdrawn", user_id)
    return d


def check_heartbeats(db: Session, now: datetime | None = None) -> list[dict]:
    """Job: open missed-heartbeat triggers and close challenge windows that have run out. Idempotent."""
    now = _aware(now) or utcnow()
    out: list[dict] = []
    rows = db.execute(select(IwvDeposit).where(IwvDeposit.state.in_(("active", "release_pending")))).scalars().all()
    for d in rows:
        if d.state == "active" and now >= _aware(d.last_heartbeat_at) + timedelta(days=d.heartbeat_days):
            _open_trigger(db, d, "missed_heartbeat", None, f"no heartbeat for {d.heartbeat_days} days", now)
            out.append({"deposit_id": d.id, "action": "missed_heartbeat"})
        elif d.state == "release_pending" and now >= _aware(d.challenge_until):
            d.state = "releasable"
            _log(d, "challenge_window_closed", None)
            for uid in d.release_agents:
                _notify(db, uid, "Challenge window closed: your approval is needed to release the deposit", d)
            _emit(db, d, "releasable")
            out.append({"deposit_id": d.id, "action": "releasable"})
    db.flush()
    return out


def approve_release(db: Session, deposit_id: str, agent_id: str) -> IwvDeposit:
    d = get_deposit(db, deposit_id, agent_id)
    if agent_id not in d.release_agents:
        raise Forbidden("only a release agent can approve")
    if d.state == "released":
        return d
    if d.state != "releasable":
        raise Conflict("approval opens only after a trigger and a closed challenge window")
    seal = _seal()
    seal.approve_release(db, d.key_seal_id, agent_id)
    _log(d, "agent_approved", agent_id)
    if seal.is_released(db, d.key_seal_id):
        d.state, d.released_at = "released", utcnow()
        for b in active_beneficiaries(db, d):
            _notify(db, b.user_id, "A sealed deposit was released to you", d)
        _emit(db, d, "released")
    db.flush()
    return d


def active_beneficiaries(db: Session, d: IwvDeposit) -> list[IwvBeneficiary]:
    at = _aware(d.released_at) or utcnow()
    rows = db.execute(select(IwvBeneficiary).where(IwvBeneficiary.deposit_id == d.id,
                                                   IwvBeneficiary.active.is_(True))).scalars()
    return [b for b in rows if b.active_until is None or _aware(b.active_until) >= at]


def key_for(db: Session, deposit_id: str, user_id: str) -> dict:
    d = get_deposit(db, deposit_id, user_id)
    if d.state != "released" or user_id not in {b.user_id for b in active_beneficiaries(db, d)}:
        raise NotFound("nothing released to you")
    key = _seal().release_payload(db, d.key_seal_id)
    if key is None:
        raise Conflict("key not released")
    return {"key_b64": base64.b64encode(key).decode(), "artifact_sha256": d.artifact_sha256,
            "ciphertext_location": d.ciphertext_location, "version": d.version}


def record_verification(db: Session, deposit_id: str, ok: bool, source: str) -> IwvDeposit:
    """Called by the Referee/Neutral Ground job that test-runs the deposit."""
    d = get_deposit(db, deposit_id)
    if ok:
        d.last_verified_at = utcnow()
    _log(d, "verified" if ok else "verification_failed", None, source=source[:64])
    return d


def to_dict(db: Session, d: IwvDeposit, viewer_id: str | None) -> dict:
    role = role_of(db, d, viewer_id) if viewer_id else None
    out = {"id": d.id, "title": d.title, "company_id": d.company_id, "state": d.state, "version": d.version,
           "artifact_sha256": d.artifact_sha256, "artifact_seal_id": d.artifact_seal_id, "key_seal_id": d.key_seal_id,
           "release_agents": d.release_agents, "k": d.k, "arbiter_id": d.arbiter_id,
           "heartbeat_days": d.heartbeat_days, "challenge_days": d.challenge_days,
           "last_heartbeat_at": d.last_heartbeat_at.isoformat() if d.last_heartbeat_at else None,
           "last_verified_at": d.last_verified_at.isoformat() if d.last_verified_at else None,
           "trigger": d.trigger, "challenge_until": d.challenge_until.isoformat() if d.challenge_until else None,
           "released_at": d.released_at.isoformat() if d.released_at else None, "your_role": role}
    if role in ("company", "agent", "arbiter"):
        out["history"] = d.history
        out["beneficiaries"] = [{"user_id": b.user_id, "licence_ref": b.licence_ref, "active": b.active}
                                for b in db.execute(select(IwvBeneficiary).where(
                                    IwvBeneficiary.deposit_id == d.id)).scalars()]
    return out


def _emit(db: Session, d: IwvDeposit, fact: str) -> None:
    events.publish(db, f"ifwevanish.{fact}", {"deposit_id": d.id, "company_id": d.company_id, "state": d.state})


def _notify(db: Session, user_id: str, title: str, d: IwvDeposit) -> None:
    try:
        from agora.core.notify import notify

        notify(db, user_id, "ifwevanish", title, d.title, {"deposit_id": d.id})
    except Exception:
        log.exception("notify failed")


def delete_user_data(db: Session, user_id: str) -> None:
    for b in db.execute(select(IwvBeneficiary).where(IwvBeneficiary.user_id == user_id)).scalars():
        b.active = False
    for d in db.execute(select(IwvDeposit).where(IwvDeposit.company_id == user_id)).scalars():
        # a deleted company account is not proof of dissolution: the heartbeat job decides
        d.title = "[deleted]"
    db.flush()
