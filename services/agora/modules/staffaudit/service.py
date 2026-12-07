"""Staff access audit logic: record accesses, member view, transparency counts, break-glass request/approve."""
from __future__ import annotations

import os
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core.auth import Principal
from agora.core.errors import BadRequest, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from .models import BreakGlass, StaffAccess, StaffAccessSubject

MIN_REASON = 10
# Keys in a staff route's result that hold a member id (anything else named *_user_id counts too).
SUBJECT_KEYS = {"user_id", "reporter_id", "requester_id", "seller_id", "buyer_id", "author_id", "mediator_id",
                "tester_id", "proposer_id", "owner_id", "subject_id", "created_by"}
Resource = tuple[str, str | None] | str | None


def two_person_on() -> bool:
    return os.environ.get("AGORA_STAFF_TWO_PERSON", "") in ("1", "true", "yes", "on")


def grant_ttl() -> timedelta:
    try:
        minutes = int(os.environ.get("AGORA_STAFF_BREAK_GLASS_TTL_MINUTES", "15"))
    except ValueError:
        minutes = 15
    return timedelta(minutes=min(max(minutes, 1), 60))


def role_of(p: Principal) -> str:
    return "admin" if p.is_admin else "moderator" if p.is_moderator else "staff"


def _resource(resource: Resource) -> tuple[str, str]:
    if resource is None:
        return "", ""
    if isinstance(resource, str):
        rtype, _, rid = resource.partition(":")
        return rtype[:64], rid[:128]
    return (resource[0] or "")[:64], (resource[1] or "")[:128]


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def collect_subject_ids(obj: Any, depth: int = 0) -> set[str]:
    """Member-id-looking values in a route result (dicts/lists, a few levels deep)."""
    out: set[str] = set()
    if depth > 4:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and (k in SUBJECT_KEYS or str(k).endswith("_user_id")):
                out.add(v)
            elif isinstance(v, list) and str(k).endswith("user_ids"):
                out.update(x for x in v if isinstance(x, str))
            elif isinstance(v, (dict, list, tuple)):
                out |= collect_subject_ids(v, depth + 1)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out |= collect_subject_ids(v, depth + 1)
    return out


def _real_users(db: Session, ids: Iterable[str | None]) -> list[str]:
    wanted = sorted({i for i in ids if isinstance(i, str) and i})
    if not wanted:
        return []
    found: set[str] = set()
    for i in range(0, len(wanted), 500):
        found |= set(db.execute(select(User.id).where(User.id.in_(wanted[i:i + 500]))).scalars())
    return sorted(found)


def record(db: Session, p: Principal, action: str, subject_ids: Iterable[str | None] = (), resource: Resource = None,
           reason: str = "", break_glass_id: str | None = None) -> StaffAccess:
    """Append one audit row in the caller's transaction (if the request fails, the access did not happen either).
    Subject ids that are not users (group ids, unknown ids) are dropped."""
    rtype, rid = _resource(resource)
    subjects = _real_users(db, subject_ids)
    now = utcnow()
    row = StaffAccess(staff_user_id=p.user_id, role=role_of(p), action=action[:80], subject_user_ids=subjects,
                      resource_type=rtype, resource_id=rid, reason=(reason or "")[:1000], break_glass_id=break_glass_id,
                      at=now)
    db.add(row)
    db.flush()
    for s in subjects:
        db.add(StaffAccessSubject(access_id=row.id, subject_user_id=s, at=now))
    db.flush()
    return row


def for_member(db: Session, user_id: str, limit: int = 200) -> list[dict]:
    """Accesses to this member's data. Shows the staff ROLE, never the staff member's identity, and not the free-text
    reason (it may name a reporter); see docs/security/STAFF_ACCESS.md."""
    q = (select(StaffAccess).join(StaffAccessSubject, StaffAccessSubject.access_id == StaffAccess.id)
         .where(StaffAccessSubject.subject_user_id == user_id).order_by(StaffAccess.at.desc()).limit(min(limit, 500)))
    return [{"id": a.id, "at": _aware(a.at).isoformat(), "role": a.role, "action": a.action,
             "resource_type": a.resource_type, "reason_given": bool(a.reason), "break_glass": a.break_glass_id is not None}
            for a in db.execute(q).scalars()]


def transparency(db: Session) -> dict:
    """Counts only: per month and action, plus break-glass request outcomes. No ids, no reasons."""
    counts: dict[tuple[str, str], int] = {}
    for at, action in db.execute(select(StaffAccess.at, StaffAccess.action)):
        key = (_aware(at).strftime("%Y-%m"), action)
        counts[key] = counts.get(key, 0) + 1
    bg: dict[tuple[str, str], int] = {}
    for created, status in db.execute(select(BreakGlass.created_at, BreakGlass.status)):
        key = (_aware(created).strftime("%Y-%m"), status)
        bg[key] = bg.get(key, 0) + 1
    total = db.execute(select(func.count()).select_from(StaffAccess)).scalar_one()
    return {"total_accesses": total,
            "by_month_action": [{"month": m, "action": a, "count": c} for (m, a), c in sorted(counts.items())],
            "break_glass_by_month_status": [{"month": m, "status": s, "count": c} for (m, s), c in sorted(bg.items())],
            "two_person_rule": two_person_on()}


def staff_log(db: Session, limit: int = 200, offset: int = 0) -> list[dict]:
    rows = db.execute(select(StaffAccess).order_by(StaffAccess.at.desc()).limit(min(limit, 500)).offset(offset)).scalars()
    return [{"id": a.id, "at": _aware(a.at).isoformat(), "staff_user_id": a.staff_user_id, "role": a.role,
             "action": a.action, "subject_user_ids": a.subject_user_ids, "resource_type": a.resource_type,
             "resource_id": a.resource_id, "reason": a.reason, "break_glass_id": a.break_glass_id} for a in rows]


# ---- break glass ---------------------------------------------------------------------------------------------

def _check_reason(reason: str) -> str:
    reason = (reason or "").strip()
    if len(reason) < MIN_REASON:
        raise BadRequest(f"a reason of at least {MIN_REASON} characters is required to view member private content")
    return reason


def request_grant(db: Session, p: Principal, action: str, subject_ids: Iterable[str], resource: Resource,
                  reason: str) -> BreakGlass:
    rtype, rid = _resource(resource)
    g = BreakGlass(requester_id=p.user_id, requester_role=role_of(p), action=action[:80],
                   subject_user_ids=sorted({s for s in subject_ids if s}), resource_type=rtype, resource_id=rid,
                   reason=_check_reason(reason)[:1000], status="pending", expires_at=utcnow() + grant_ttl())
    db.add(g)
    db.flush()
    return g


def _get(db: Session, grant_id: str) -> BreakGlass:
    g = db.get(BreakGlass, grant_id)
    if g is None:
        raise NotFound("break-glass request not found")
    return g


def decide_grant(db: Session, p: Principal, grant_id: str, approve: bool) -> BreakGlass:
    g = _get(db, grant_id)
    if g.requester_id == p.user_id:
        raise Forbidden("a second staff member must decide; you cannot approve your own request")
    if g.status != "pending":
        raise BadRequest(f"request is {g.status}")
    now = utcnow()
    if _aware(g.expires_at) <= now:
        raise BadRequest("request expired")
    g.status, g.approver_id, g.decided_at = ("approved" if approve else "denied"), p.user_id, now
    if approve:
        g.expires_at = now + grant_ttl()
    db.flush()
    record(db, p, "staffaudit.break_glass_" + ("approve" if approve else "deny"), g.subject_user_ids,
           ("break_glass", g.id), "second-person review")
    return g


def pending(db: Session) -> list[BreakGlass]:
    now = utcnow()
    rows = db.execute(select(BreakGlass).where(BreakGlass.status == "pending")
                      .order_by(BreakGlass.created_at)).scalars()
    return [g for g in rows if _aware(g.expires_at) > now]


def grant_view(g: BreakGlass) -> dict:
    return {"id": g.id, "requester_id": g.requester_id, "requester_role": g.requester_role, "action": g.action,
            "subject_user_ids": g.subject_user_ids, "resource_type": g.resource_type, "resource_id": g.resource_id,
            "reason": g.reason, "status": g.status, "approver_id": g.approver_id,
            "expires_at": _aware(g.expires_at).isoformat()}


def break_glass(db: Session, p: Principal, action: str, subject_ids: Iterable[str], resource: Resource, reason: str,
                grant_id: str | None = None) -> StaffAccess:
    """Gate for a staff route that shows member private content. Requires a reason; with AGORA_STAFF_TWO_PERSON=1
    also an approved, unexpired grant made by this staff member for this action and resource, covering the
    subjects. Records the access (with the grant id) and returns the audit row."""
    if p.is_agent:
        raise Forbidden("AI agents cannot use break-glass access")
    reason = _check_reason(reason)
    subjects = [s for s in subject_ids if s]
    gid = None
    if two_person_on():
        if not grant_id:
            raise Forbidden("two-person rule: request break-glass access and have a second staff member approve it")
        g = _get(db, grant_id)
        rtype, rid = _resource(resource)
        if (g.requester_id != p.user_id or g.status != "approved" or g.action != action[:80]
                or g.resource_type != rtype or g.resource_id != rid or not set(subjects) <= set(g.subject_user_ids)):
            raise Forbidden("break-glass grant does not cover this access")
        if _aware(g.expires_at) <= utcnow():
            raise Forbidden("break-glass grant expired")
        g.used = True
        gid = g.id
    return record(db, p, action, subjects, resource, reason, break_glass_id=gid or "single-person")
