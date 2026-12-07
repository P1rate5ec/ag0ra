"""Bring-your-own-server workspaces and mesh devices.

Lifecycle (provider `own_server`): enrolling -> active -> unreachable -> detached. No billing, no wallet.
The machine proves it holds its Ed25519 key at enrolment (proof of possession over the token hash) and signs every
heartbeat; Agora stores the PUBLIC key only. Detaching never touches data on the machine.

Agora verifies nothing about the machine or the group's declaration (who administers it, policy reference,
"attested environment"): it records what the group says. Whether a machine is acceptable for controlled-access data
is the group's institution's decision, not Agora's.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
import secrets
from datetime import UTC, datetime, timedelta

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.notify import notify

from . import mesh as meshmod
from .lifecycle import LIVE_STATES, audit, transition
from .models import EnrolmentToken, MeshDevice, OwnServer, Workspace
from .templates import TEMPLATES

log = logging.getLogger("agora.workspaces")

TOKEN_TTL = timedelta(hours=1)
HEARTBEAT_INTERVAL = 300  # seconds; the install script uses the same value
MISSED_BEFORE_UNREACHABLE = 3
ENROL_GRACE = timedelta(hours=1)  # token used but no first heartbeat within this long -> enrolment failed
DEVICE_KEY_TTL = timedelta(minutes=15)
CLOCK_SKEW = timedelta(minutes=5)
MAX_DEVICES_PER_MEMBER = 5
FLAG_PLATFORM_FEE = "AGORA_FLAG_OWN_SERVER_FEE"  # flat platform fee: OFF by default, needs legal review
DECLARATION_NOTICE = ("This is the group's own declaration. Agora does not verify it and does not certify any "
                      "machine, administrator, or institutional policy. Controlled-access data (for example NIH "
                      "controlled-access data) needs an environment your institution has approved.")


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def parse_machine_key(value: str) -> tuple[Ed25519PublicKey, str]:
    try:
        raw = base64.b64decode(value, validate=True)
        if len(raw) != 32:
            raise ValueError
        return Ed25519PublicKey.from_public_bytes(raw), _b64(raw)
    except (ValueError, binascii.Error) as exc:
        raise BadRequest("machine public key must be base64 of a 32-byte Ed25519 key") from exc


def _verify(pub_b64: str, signature_b64: str, message: bytes) -> bool:
    try:
        pub, _ = parse_machine_key(pub_b64)
        pub.verify(base64.b64decode(signature_b64, validate=True), message)
        return True
    except (InvalidSignature, BadRequest, ValueError, binascii.Error):
        return False


def enrol_message(workspace_id: str, token_hash: str) -> bytes:
    return f"agora-enrol-v1\n{workspace_id}\n{token_hash}".encode()


def heartbeat_message(workspace_id: str, seq: int, ts: int, body: bytes) -> bytes:
    return f"agora-heartbeat-v1\n{workspace_id}\n{seq}\n{ts}\n{hashlib.sha256(body).hexdigest()}".encode()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def mesh_domain() -> str:
    return os.environ.get("AGORA_MESH_DOMAIN", "mesh.agora.invalid")


def login_server() -> str:
    return os.environ.get("AGORA_HEADSCALE_PUBLIC_URL", "https://hs.agora.invalid")


def _clean_declaration(d: dict) -> dict:
    admin = str(d.get("administrator", "")).strip()[:200]
    if not admin:
        raise BadRequest("declare who administers the machine")
    return {"administrator": admin, "policy_reference": str(d.get("policy_reference", "")).strip()[:300],
            "attested_environment": bool(d.get("attested_environment", False)),
            "attestation_note": str(d.get("attestation_note", "")).strip()[:500],
            "notice": DECLARATION_NOTICE}


def get_own(db: Session, ws: Workspace) -> OwnServer:
    o = db.execute(select(OwnServer).where(OwnServer.workspace_id == ws.id)).scalar_one_or_none()
    if o is None:
        raise NotFound("not an own-server workspace")
    return o


def _issue_token(db: Session, ws: Workspace, actor_id: str, now: datetime) -> tuple[str, datetime]:
    for t in db.execute(select(EnrolmentToken).where(EnrolmentToken.workspace_id == ws.id,
                                                     EnrolmentToken.used_at.is_(None))).scalars():
        t.used_at = now  # an older unused token stops working when a new one is issued
    token = "agora-enrol-" + secrets.token_urlsafe(32)
    row = EnrolmentToken(workspace_id=ws.id, token_hash=_hash(token), created_by=actor_id, expires_at=now + TOKEN_TTL)
    db.add(row)
    db.flush()
    return token, row.expires_at


def request_enrolment(db: Session, group_id: str, actor_id: str, *, template: str, declaration: dict,
                      admin_keys: list[dict], encrypted_volume: bool = False, platform_fee: bool = False,
                      now: datetime | None = None, installs: dict | None = None) -> dict:
    now = now or datetime.now(UTC)
    groups.require_group_admin(db, group_id, actor_id)
    from .service import live_workspace_for_group

    if live_workspace_for_group(db, group_id) is not None:
        raise Conflict("this group already has a workspace")
    if template not in TEMPLATES:
        raise BadRequest("unknown template")
    if platform_fee and os.environ.get(FLAG_PLATFORM_FEE, "0") != "1":
        raise BadRequest("the platform fee is not enabled")
    decl = _clean_declaration(declaration)
    if not admin_keys:
        raise BadRequest("at least one admin public key is required")
    for k in admin_keys:
        m = groups.membership(db, group_id, k.get("user_id", ""))
        if m is None or m.role != "admin":
            raise BadRequest("keys may only be registered for group admins")
    from .service import check_installs

    sel = check_installs(installs)
    ws = Workspace(group_id=group_id, created_by=actor_id, provider="own_server", region="own", plan="own",
                   template=template, monthly_price_minor=0, state="enrolling", installs=sel or None)
    db.add(ws)
    db.flush()
    ws.hostname = f"ws-{ws.id[:12]}.{mesh_domain()}"
    db.add(OwnServer(workspace_id=ws.id, declaration=decl, encrypted_volume=encrypted_volume,
                     platform_fee_enabled=platform_fee))
    audit(db, ws, "enrolment_requested", actor_id, {"template": template, "encrypted_volume": encrypted_volume,
                                                    "attested_environment_declared": decl["attested_environment"]},
          None, "enrolling")
    from .service import _store_key

    for k in admin_keys:
        _store_key(db, ws, k["user_id"], k.get("public_key", ""))
    meshmod.get_mesh_provider().ensure_group(group_id)
    token, exp = _issue_token(db, ws, actor_id, now)
    return {"workspace": ws, "token": token, "expires_at": exp}


def install_script(db: Session, ws: Workspace, token: str, agora_url: str) -> str:
    from .lifecycle import _recipients
    from .ownscript import render_install_script

    o = get_own(db, ws)
    return render_install_script(
        workspace_id=ws.id, template=ws.template, hostname=ws.hostname, node_name=f"ws-{ws.id[:12]}",
        recipients=_recipients(db, ws), upload_rules=list(ws.upload_rules or []),
        encrypted_volume=o.encrypted_volume, data_volume_gb=20, agora_url=agora_url,
        login_server=login_server(), token=token, installs=ws.installs or None)


def reissue_token(db: Session, ws: Workspace, actor_id: str, now: datetime | None = None) -> tuple[str, datetime]:
    groups.require_group_admin(db, ws.group_id, actor_id)
    if ws.provider != "own_server" or ws.state != "enrolling":
        raise Conflict("only a workspace that is still enrolling can get a new token")
    o = get_own(db, ws)
    if o.machine_public_key:
        raise Conflict("a machine already enrolled; wait for its first heartbeat or detach")
    token, exp = _issue_token(db, ws, actor_id, now or datetime.now(UTC))
    audit(db, ws, "enrolment_token_reissued", actor_id)
    return token, exp


def complete_enrolment(db: Session, workspace_id: str, token: str, machine_public_key: str, proof: str,
                       now: datetime | None = None) -> dict:
    """Called by the install script. One generic error for every failure, so tokens cannot be probed."""
    now = now or datetime.now(UTC)
    bad = Forbidden("invalid or expired enrolment token")
    row = db.execute(select(EnrolmentToken).where(EnrolmentToken.token_hash == _hash(token))).scalar_one_or_none()
    ws = db.get(Workspace, workspace_id)
    if (row is None or ws is None or row.workspace_id != ws.id or ws.provider != "own_server"
            or ws.state != "enrolling" or row.used_at is not None or _aware(row.expires_at) <= now):
        raise bad
    own = get_own(db, ws)
    _, key_b64 = parse_machine_key(machine_public_key)
    if own.machine_public_key or not _verify(key_b64, proof, enrol_message(ws.id, row.token_hash)):
        raise bad
    row.used_at = now  # single use: consumed before anything else can fail
    own.machine_public_key = key_b64
    own.fingerprint = hashlib.sha256(base64.b64decode(key_b64)).hexdigest()[:32]
    own.enrolled_at = now
    provider = meshmod.get_mesh_provider()
    provider.ensure_group(ws.group_id)
    key = provider.create_key(ws.group_id, "server", timedelta(minutes=30))
    db.add(MeshDevice(workspace_id=ws.id, group_id=ws.group_id, user_id=None, kind="server", label="server",
                      node_name=f"ws-{ws.id[:12]}", key_id=key.id, key_expires_at=key.expires_at, state="pending"))
    audit(db, ws, "machine_enrolled", None, {"fingerprint": own.fingerprint})
    db.flush()
    return {"workspace_id": ws.id, "hostname": ws.hostname, "node_name": f"ws-{ws.id[:12]}",
            "mesh": {"login_server": login_server(), "auth_key": key.key, "expires_at": key.expires_at.isoformat()},
            "heartbeat_interval_seconds": HEARTBEAT_INTERVAL}


def heartbeat(db: Session, workspace_id: str, seq: int, ts: int, signature: str, body: bytes,
              now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    bad = Forbidden("heartbeat rejected")
    ws = db.get(Workspace, workspace_id)
    if ws is None or ws.provider != "own_server" or ws.state not in ("enrolling", "active", "unreachable"):
        raise bad
    own = get_own(db, ws)
    if not own.machine_public_key or not _verify(own.machine_public_key, signature,
                                                 heartbeat_message(ws.id, seq, ts, body)):
        raise bad
    if abs(now - datetime.fromtimestamp(ts, UTC)) > CLOCK_SKEW or seq <= own.last_seq:
        raise bad  # stale or replayed
    try:
        report = json.loads(body or b"{}")
    except ValueError as exc:
        raise BadRequest("heartbeat body must be JSON") from exc
    own.last_seq, own.last_heartbeat_at = seq, now
    own.last_report = _clean_report(report if isinstance(report, dict) else {})
    if ws.state == "enrolling":
        transition(db, ws, "active", "first_heartbeat")
        _post_ready(db, ws)
    elif ws.state == "unreachable":
        transition(db, ws, "active", "heartbeat_resumed")
    db.flush()
    return {"ok": True, "state": ws.state, "interval_seconds": HEARTBEAT_INTERVAL}


def _clean_report(r: dict) -> dict:
    """Keep only a small whitelist of operational facts. Never file names, users or content."""
    out: dict = {}
    for k in ("agent_version", "mesh_ip"):
        if isinstance(r.get(k), str):
            out[k] = r[k][:64]
    for k in ("disk_free_gb", "uptime_seconds", "cpu_seconds", "storage_gb"):
        if isinstance(r.get(k), (int, float)) and not isinstance(r.get(k), bool):
            out[k] = r[k]
    if isinstance(r.get("services"), dict):
        out["services"] = {str(k)[:32]: bool(v) for k, v in list(r["services"].items())[:20]}
    return out


def _post_ready(db: Session, ws: Workspace) -> None:
    try:
        groups.post_to_group(db, ws.group_id, "Your group's own server joined the private mesh and is ready "
                             f"(https://{ws.hostname} from a device on the mesh). Agora cannot read it.",
                             topic="workspace")
    except Exception:
        log.exception("could not post own-server ready notice")


def _admins(db: Session, group_id: str) -> list[str]:
    return [u for u in groups.member_ids(db, group_id, humans_only=True)
            if (m := groups.membership(db, group_id, u)) and m.role == "admin"]


def tick_one(db: Session, ws: Workspace, now: datetime) -> None:
    own = get_own(db, ws)
    if ws.state == "enrolling":
        tokens = db.execute(select(EnrolmentToken).where(EnrolmentToken.workspace_id == ws.id)).scalars().all()
        live = [t for t in tokens if t.used_at is None and _aware(t.expires_at) > now]
        used = [t for t in tokens if own.machine_public_key and t.used_at is not None]
        stuck = own.machine_public_key and own.enrolled_at and now - _aware(own.enrolled_at) > ENROL_GRACE
        if (not own.machine_public_key and not live) or stuck:
            detach(db, ws, None, "enrolment_expired" if not used else "enrolment_incomplete")
        return
    if ws.state == "active":
        last = _aware(own.last_heartbeat_at) or _aware(own.enrolled_at) or now
        if now - last > timedelta(seconds=HEARTBEAT_INTERVAL * MISSED_BEFORE_UNREACHABLE):
            transition(db, ws, "unreachable", "heartbeats_missed", details={"last_heartbeat": last.isoformat()})
            for a in _admins(db, ws.group_id):
                notify(db, a, "workspaces.unreachable", "Your own server stopped reporting",
                       "No heartbeat for a while. Check the machine and the agora-heartbeat service. Your data is "
                       "untouched.", {"workspace_id": ws.id})


def detach(db: Session, ws: Workspace, actor_id: str | None, via: str) -> None:
    """Remove the machine from Agora and the mesh. NEVER touches data on the machine."""
    if ws.provider != "own_server" or ws.state == "detached":
        return
    own = get_own(db, ws)
    failed = False
    try:
        provider = meshmod.get_mesh_provider()
        for n in provider.list_nodes(ws.group_id):
            if meshmod.server_tag(ws.group_id) in n.tags and n.name.startswith(f"ws-{ws.id[:12]}"):
                provider.expire_node(n.id)
    except Exception:
        failed = True
        log.exception("mesh cleanup failed while detaching %s", ws.id)
    for d in db.execute(select(MeshDevice).where(MeshDevice.workspace_id == ws.id, MeshDevice.kind == "server",
                                                 MeshDevice.state.in_(("pending", "active")))).scalars():
        d.state = "revoked"
    own.machine_public_key = None  # heartbeats stop verifying
    own.detached_at = datetime.now(UTC)
    transition(db, ws, "detached", "detached", actor_id,
               {"via": via, "mesh_cleanup_failed": failed, "data_untouched": True})
    try:
        groups.post_to_group(db, ws.group_id, "The group's own server was detached from Agora. Nothing on the "
                             "machine was changed or deleted.", topic="workspace")
    except Exception:
        log.exception("could not post detach notice")


# ---- member devices on the mesh --------------------------------------------------------------------------

def request_device_key(db: Session, ws: Workspace, user_id: str, label: str, now: datetime | None = None) -> dict:
    """A member asks for a key for their laptop or phone. Short-lived, single use; the secret is shown once."""
    now = now or datetime.now(UTC)
    groups.require_member(db, ws.group_id, user_id)
    if ws.state not in ("active", "unreachable", "low_balance", "grace"):
        raise Conflict("the workspace is not up")
    label = (label or "device").strip()[:40] or "device"
    mine = db.execute(select(MeshDevice).where(MeshDevice.workspace_id == ws.id, MeshDevice.user_id == user_id,
                                               MeshDevice.kind == "device",
                                               MeshDevice.state.in_(("pending", "active")))).scalars().all()
    if len(mine) >= MAX_DEVICES_PER_MEMBER:
        raise Conflict("device limit reached; remove one first")
    provider = meshmod.get_mesh_provider()
    provider.ensure_group(ws.group_id)
    key = provider.create_key(ws.group_id, "device", DEVICE_KEY_TTL)
    dev = MeshDevice(workspace_id=ws.id, group_id=ws.group_id, user_id=user_id, kind="device", label=label,
                     key_id=key.id, key_expires_at=key.expires_at)
    db.add(dev)
    db.flush()
    dev.node_name = f"d-{dev.id[:12]}"
    audit(db, ws, "device_key_issued", user_id, {"device_id": dev.id, "label": label})
    return {"device_id": dev.id, "node_name": dev.node_name, "auth_key": key.key,
            "expires_at": key.expires_at.isoformat(), "login_server": login_server(), "hostname": ws.hostname,
            "single_use": True,
            "command": f"tailscale up --login-server={login_server()} --auth-key=<this key> "
                       f"--hostname={dev.node_name}",
            "note": "Shown once. It works for one device and expires in 15 minutes."}


def list_devices(db: Session, ws: Workspace, user_id: str) -> list[dict]:
    groups.require_member(db, ws.group_id, user_id)
    rows = db.execute(select(MeshDevice).where(MeshDevice.workspace_id == ws.id, MeshDevice.user_id == user_id,
                                               MeshDevice.kind == "device")).scalars().all()
    now = datetime.now(UTC)
    return [{"id": d.id, "label": d.label, "node_name": d.node_name,
             "state": "expired" if d.state == "pending" and _aware(d.key_expires_at) <= now else d.state}
            for d in rows]


def revoke_device(db: Session, ws: Workspace, device_id: str, actor_id: str) -> None:
    d = db.get(MeshDevice, device_id)
    if d is None or d.workspace_id != ws.id or d.kind != "device":
        raise NotFound("device not found")
    if d.user_id != actor_id:
        groups.require_group_admin(db, ws.group_id, actor_id)
    _expire_device(db, d)
    audit(db, ws, "device_revoked", actor_id, {"device_id": d.id})


def _expire_device(db: Session, d: MeshDevice) -> bool:
    ok = True
    try:
        provider = meshmod.get_mesh_provider()
        provider.expire_key(d.group_id, d.key_id)
        for n in provider.list_nodes(d.group_id):
            if n.name == d.node_name or (d.key_id and n.key_id == d.key_id):
                provider.expire_node(n.id)
    except Exception:
        ok = False
        log.exception("mesh device expiry failed for %s", d.id)
    d.state = "revoked"
    return ok


def on_member_left(db: Session, group_id: str, user_id: str) -> int:
    """Expire every mesh device of a member who left the group. Returns how many were revoked."""
    rows = db.execute(select(MeshDevice).where(MeshDevice.group_id == group_id, MeshDevice.user_id == user_id,
                                               MeshDevice.kind == "device",
                                               MeshDevice.state.in_(("pending", "active")))).scalars().all()
    for d in rows:
        _expire_device(db, d)
        ws = db.get(Workspace, d.workspace_id)
        if ws is not None:
            audit(db, ws, "device_revoked", None, {"device_id": d.id, "reason": "member_left"})
    return len(rows)


def sync_policy(db: Session) -> dict:
    """Regenerate and push the whole tailnet policy from the groups that have a live mesh workspace."""
    rows = db.execute(select(Workspace).where(Workspace.state.in_(LIVE_STATES))).scalars().all()
    policy = meshmod.build_acl(sorted({w.group_id for w in rows if w.state not in ("failed", "paused")}))
    meshmod.get_mesh_provider().set_policy(policy)
    return policy


def public_view(db: Session, ws: Workspace) -> dict:
    o = get_own(db, ws)
    return {"declaration": o.declaration, "encrypted_volume": o.encrypted_volume, "fingerprint": o.fingerprint,
            "last_heartbeat_at": o.last_heartbeat_at.isoformat() if o.last_heartbeat_at else None,
            "report": o.last_report, "platform_fee_enabled": o.platform_fee_enabled, "billing": "none",
            "agora_verifies_nothing": DECLARATION_NOTICE}

