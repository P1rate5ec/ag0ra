"""Neutral Ground control plane: proposal, acceptance, provisioning, manifests, 2-of-2 exports, expiry, wipe."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.groups import get_group, member_ids, membership
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from .models import AuditEntry, ExportRequest, GroundSession, ManifestItem
from .provider import get_provider

HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_TTL_DAYS = 30
MAX_ITEMS = 200


def aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def audit(db: Session, session_id: str, actor_id: str, action: str, data: dict | None = None) -> None:
    db.add(AuditEntry(session_id=session_id, actor_id=actor_id, action=action, data=data or {}))
    db.flush()


def _seal_hash(db: Session, owner_id: str, sha: str, kind: str, meta: dict) -> str | None:
    try:
        from agora.modules.seal import api as seal_api
    except ImportError:  # pragma: no cover - seal module missing
        return None
    return seal_api.seal_hash(db, owner_id, sha, kind, meta)["seal_id"]


def _seal_record(db: Session, owner_id: str, record: dict, kind: str) -> str | None:
    try:
        from agora.modules.seal import api as seal_api
    except ImportError:  # pragma: no cover
        return None
    payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    return seal_api.seal_payload(db, owner_id, payload, kind, meta={"record": record})["seal_id"]


def require_human_user(db: Session, user_id: str) -> None:
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("user not found")
    if user.is_agent:
        raise Forbidden("AI agents cannot do this; a human must approve")


def _admin_of(db: Session, group_id: str, user_id: str) -> bool:
    m = membership(db, group_id, user_id)
    return m is not None and m.role == "admin"


def get_session(db: Session, session_id: str) -> GroundSession:
    s = db.get(GroundSession, session_id)
    if s is None:
        raise NotFound("session not found")
    return s


def side_of(db: Session, s: GroundSession, user_id: str) -> str:
    """The group id the user acts for in this session; 404 for outsiders (no existence leak)."""
    for gid in (s.group_a_id, s.group_b_id):
        if membership(db, gid, user_id) is not None:
            return gid
    raise NotFound("session not found")


def _notify_admins(db: Session, group_id: str, kind: str, title: str, data: dict) -> None:
    for uid in member_ids(db, group_id, humans_only=True):
        if _admin_of(db, group_id, uid):
            notify(db, uid, kind, title, "", data)


def open_session(db: Session, group_a_id: str, group_b_id: str, opened_by: str, purpose: str,
                 meta: dict | None = None, ttl_days: int = MAX_TTL_DAYS) -> GroundSession:
    if group_a_id == group_b_id:
        raise BadRequest("two different groups are needed")
    get_group(db, group_a_id)
    get_group(db, group_b_id)
    require_human_user(db, opened_by)
    if not _admin_of(db, group_a_id, opened_by):
        raise Forbidden("group admins only")
    if membership(db, group_b_id, opened_by) is not None:
        raise BadRequest("the opener must not belong to both groups")
    if not 1 <= ttl_days <= MAX_TTL_DAYS:
        raise BadRequest(f"ttl_days must be 1..{MAX_TTL_DAYS}")
    s = GroundSession(group_a_id=group_a_id, group_b_id=group_b_id, opened_by=opened_by, purpose=purpose[:2000],
                      meta=meta or {}, accepted_a_by=opened_by, ttl_days=ttl_days, provider=get_provider().name)
    db.add(s)
    db.flush()
    audit(db, s.id, opened_by, "proposed", {"group_a_id": group_a_id, "group_b_id": group_b_id})
    events.publish(db, "neutralground.proposed", {"session_id": s.id, "group_a_id": group_a_id, "group_b_id": group_b_id})
    _notify_admins(db, group_b_id, "neutralground.proposed", "A group proposes a Neutral Ground session",
                   {"session_id": s.id})
    return s


def accept_session(db: Session, session_id: str, user_id: str) -> GroundSession:
    s = get_session(db, session_id)
    side = side_of(db, s, user_id)
    require_human_user(db, user_id)
    if side != s.group_b_id or not _admin_of(db, side, user_id):
        raise Forbidden("an admin of the invited group must accept")
    if s.status != "proposed":
        raise Conflict(f"session is {s.status}")
    try:
        from agora.modules.moderation import api as mod_api

        if mod_api.is_blocked(db, s.opened_by, user_id):
            raise Forbidden("blocked")
    except ImportError:  # pragma: no cover
        pass
    s.accepted_b_by = user_id
    audit(db, s.id, user_id, "accepted")
    provider = get_provider()
    try:
        info = provider.provision(s.id, [s.group_a_id, s.group_b_id], s.ttl_days)
    except Exception as exc:  # noqa: BLE001 - provider failures become a state, not a 500
        s.status = "failed"
        audit(db, s.id, "system", "provision_failed", {"error": type(exc).__name__})
        db.flush()
        return s
    now = utcnow()
    s.provider_ref = info["ref"]
    s.attested = bool(info.get("attested"))
    s.status = "open"
    s.opened_at = now
    s.expires_at = now + timedelta(days=s.ttl_days)
    audit(db, s.id, "system", "provisioned", {"provider": provider.name, "attested": s.attested})
    db.flush()
    events.publish(db, "neutralground.opened", {"session_id": s.id, "expires_at": s.expires_at.isoformat()})
    return s


def cancel_session(db: Session, session_id: str, user_id: str) -> GroundSession:
    s = get_session(db, session_id)
    side = side_of(db, s, user_id)
    if not _admin_of(db, side, user_id):
        raise Forbidden("group admins only")
    if s.status != "proposed":
        raise Conflict(f"session is {s.status}")
    s.status = "cancelled"
    audit(db, s.id, user_id, "cancelled")
    return s


def _require_open(db: Session, s: GroundSession) -> None:
    expire_if_due(db, s)
    if s.status != "open":
        raise Conflict(f"session is {s.status}")


def submit_manifest(db: Session, session_id: str, group_id: str, user_id: str, items: list[dict]) -> list[ManifestItem]:
    s = get_session(db, session_id)
    side = side_of(db, s, user_id)
    if side != group_id:
        raise Forbidden("you can only load material for your own group")
    _require_open(db, s)
    existing = db.execute(select(ManifestItem).where(ManifestItem.session_id == s.id)).scalars().all()
    if len(existing) + len(items) > MAX_ITEMS or not items:
        raise BadRequest(f"1..{MAX_ITEMS} items per session")
    out = []
    for it in items:
        name, sha = str(it.get("name", ""))[:256].strip(), str(it.get("sha256", "")).lower()
        if not name or not HEX64.match(sha):
            raise BadRequest("each item needs a name and a 64-hex sha256")
        seal_id = _seal_hash(db, user_id, sha, "neutralground.upload", {"session_id": s.id, "group_id": group_id})
        row = ManifestItem(session_id=s.id, group_id=group_id, user_id=user_id, name=name, sha256=sha, seal_id=seal_id)
        db.add(row)
        out.append(row)
    db.flush()
    audit(db, s.id, user_id, "manifest", {"group_id": group_id, "count": len(items)})
    return out


def request_export(db: Session, session_id: str, requested_by: str, artifact_name: str, sha256: str,
                   summary: str) -> ExportRequest:
    s = get_session(db, session_id)
    side_of(db, s, requested_by)
    _require_open(db, s)
    sha = sha256.lower()
    if not HEX64.match(sha) or not artifact_name.strip():
        raise BadRequest("artifact_name and a 64-hex sha256 are required")
    e = ExportRequest(session_id=s.id, requested_by=requested_by, artifact_name=artifact_name.strip()[:256],
                      sha256=sha, summary=summary[:4000], signatures={})
    db.add(e)
    db.flush()
    audit(db, s.id, requested_by, "export_requested", {"export_id": e.id, "sha256": sha})
    for gid in (s.group_a_id, s.group_b_id):
        _notify_admins(db, gid, "neutralground.export_requested", "An export from Neutral Ground needs your signature",
                       {"session_id": s.id, "export_id": e.id})
    return e


def sign_export(db: Session, export_id: str, user_id: str) -> ExportRequest:
    e = db.get(ExportRequest, export_id)
    if e is None:
        raise NotFound("export not found")
    s = get_session(db, e.session_id)
    side = side_of(db, s, user_id)
    require_human_user(db, user_id)
    if not _admin_of(db, side, user_id):
        raise Forbidden("group admins only")
    from .guards import refuse_if_paused

    refuse_if_paused(db, "exports")
    _require_open(db, s)
    if e.status != "pending":
        raise Conflict(f"export is {e.status}")
    if side in (e.signatures or {}):
        raise Conflict("your group already signed")
    sigs = dict(e.signatures or {})
    sigs[side] = {"user_id": user_id, "at": utcnow().isoformat()}
    e.signatures = sigs
    audit(db, s.id, user_id, "export_signed", {"export_id": e.id, "group_id": side})
    if s.group_a_id in sigs and s.group_b_id in sigs:
        e.status = "released"
        e.released_at = utcnow()
        e.seal_id = _seal_hash(db, user_id, e.sha256, "neutralground.export",
                               {"session_id": s.id, "export_id": e.id, "signatures": sigs})
        audit(db, s.id, "system", "export_released", {"export_id": e.id, "seal_id": e.seal_id})
        events.publish(db, "neutralground.export_released",
                       {"session_id": s.id, "export_id": e.id, "sha256": e.sha256, "seal_id": e.seal_id})
    db.flush()
    return e


def do_wipe(db: Session, s: GroundSession, actor_id: str, reason: str) -> GroundSession:
    if s.status == "wiped":
        return s
    if s.status not in ("open", "failed"):
        raise Conflict(f"session is {s.status}")
    evidence: dict = {}
    if s.provider_ref:
        result = get_provider().destroy(s.provider_ref)
        if not result.get("destroyed"):
            audit(db, s.id, actor_id, "wipe_failed")
            raise Conflict("provider could not destroy the ground; retry")
        evidence = result.get("evidence") or {}
    for e in db.execute(select(ExportRequest).where(ExportRequest.session_id == s.id,
                                                    ExportRequest.status == "pending")).scalars():
        e.status = "voided"
    now = utcnow()
    items = db.execute(select(ManifestItem).where(ManifestItem.session_id == s.id)).scalars().all()
    record = {"type": "neutralground.wipe/v1", "session_id": s.id, "groups": [s.group_a_id, s.group_b_id],
              "provider": s.provider, "provider_ref": s.provider_ref, "attested": s.attested,
              "reason": reason, "at": now.isoformat(), "items": len(items), "evidence": evidence}
    s.wipe_seal_id = _seal_record(db, actor_id, record, "neutralground.wipe")
    s.status = "wiped"
    s.wiped_at = now
    s.wipe_reason = reason
    audit(db, s.id, actor_id, "wiped", {"reason": reason, "seal_id": s.wipe_seal_id})
    db.flush()
    events.publish(db, "neutralground.wiped", {"session_id": s.id, "seal_id": s.wipe_seal_id, "reason": reason})
    return s


def wipe(db: Session, session_id: str, user_id: str) -> GroundSession:
    s = get_session(db, session_id)
    side = side_of(db, s, user_id)
    require_human_user(db, user_id)
    if not _admin_of(db, side, user_id):
        raise Forbidden("group admins only")
    return do_wipe(db, s, user_id, "requested")


def expire_if_due(db: Session, s: GroundSession, now: datetime | None = None) -> bool:
    now = now or utcnow()
    if s.status == "open" and s.expires_at and aware(s.expires_at) <= now:  # type: ignore[operator]
        do_wipe(db, s, "system", "expired")
        return True
    return False


def expire_due(db: Session, now: datetime | None = None) -> int:
    """Job: wipe every open session past its expiry. Run from a worker/cron."""
    n = 0
    for s in db.execute(select(GroundSession).where(GroundSession.status == "open")).scalars().all():
        n += expire_if_due(db, s, now)
    return n


def to_dict(db: Session, s: GroundSession, viewer_group: str | None = None) -> dict:
    """Public shape. Manifest item names/hashes are shown only for the viewer's own group; the other
    side's material is reported as a count."""
    items = db.execute(select(ManifestItem).where(ManifestItem.session_id == s.id)).scalars().all()
    exports = db.execute(select(ExportRequest).where(ExportRequest.session_id == s.id)
                         .order_by(ExportRequest.created_at)).scalars().all()
    counts = {s.group_a_id: 0, s.group_b_id: 0}
    for it in items:
        counts[it.group_id] = counts.get(it.group_id, 0) + 1
    out = {
        "session_id": s.id, "group_a_id": s.group_a_id, "group_b_id": s.group_b_id, "opened_by": s.opened_by,
        "purpose": s.purpose, "meta": s.meta or {}, "status": s.status, "accepted": {
            s.group_a_id: s.accepted_a_by is not None, s.group_b_id: s.accepted_b_by is not None},
        "provider": s.provider, "attested": s.attested, "ttl_days": s.ttl_days,
        "opened_at": _iso(s.opened_at), "expires_at": _iso(s.expires_at), "wiped_at": _iso(s.wiped_at),
        "wipe_reason": s.wipe_reason, "wipe_seal_id": s.wipe_seal_id, "manifest_counts": counts,
        "exports": [export_dict(e) for e in exports],
    }
    if viewer_group:
        out["my_manifest"] = [{"name": i.name, "sha256": i.sha256, "seal_id": i.seal_id}
                              for i in items if i.group_id == viewer_group]
    return out


def export_dict(e: ExportRequest) -> dict:
    return {"export_id": e.id, "session_id": e.session_id, "requested_by": e.requested_by,
            "artifact_name": e.artifact_name, "sha256": e.sha256, "summary": e.summary, "status": e.status,
            "signed_by_groups": sorted((e.signatures or {}).keys()), "seal_id": e.seal_id,
            "released_at": _iso(e.released_at)}


def _iso(dt: datetime | None) -> str | None:
    return aware(dt).isoformat() if dt else None  # type: ignore[union-attr]
