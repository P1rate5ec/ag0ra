"""Direct staff bans and unbans, two-person (independent review, safety #3).

The report flow (reports.py) already needs two staff members for a suspension or ban. The direct routes
(`/v1/account/admin/users/{id}/ban|unban`, `/v1/moderation/users/{id}/unban`) used to let one moderator act alone.
They now go through the same rule:

- The first call PROPOSES: a staff-sourced report row (`source="staff"`, `target_kind="user"`) with
  `proposed_action` and status `awaiting_second`. Nothing changes for the member yet. It shows in the moderation queue.
- A call by a DIFFERENT staff member CONFIRMS and applies it. The proposer calling again gets 403.
- Only an admin may propose or confirm an action against an admin. Nobody acts on themselves.
- A proposal older than PROPOSAL_TTL is closed as expired and the next call proposes afresh.
- Every step goes to the moderation audit log; the routes add the staff audit log. A confirmed ban is a ModAction
  (appealable), exactly like a ban from a report.
"""
from __future__ import annotations

from datetime import UTC, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from .models import Report

PROPOSAL_TTL = timedelta(days=7)
STAFF_SOURCE = "staff"
ACTIONS = ("ban", "suspend", "unban")


def _aware(dt: Any) -> Any:
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def _pending(db: Session, user_id: str, action: str) -> Report | None:
    from . import reports

    return db.execute(select(Report).where(
        Report.source == STAFF_SOURCE, Report.target_user_id == user_id, Report.proposed_action == action,
        Report.status == reports.AWAITING).order_by(Report.created_at.desc())).scalars().first()


def _expire_stale(db: Session, rep: Report | None) -> Report | None:
    from . import service

    if rep is None or rep.proposed_at is None or _aware(rep.proposed_at) > utcnow() - PROPOSAL_TTL:
        return rep
    rep.status, rep.resolution, rep.resolution_note = "resolved", "dismiss", "proposal expired"
    rep.resolved_at = utcnow()
    service.audit(db, rep.proposed_by or "system", f"staff.{rep.proposed_action}.expired", "report", rep.id,
                  {"target_user_id": rep.target_user_id})
    db.flush()
    return None


def _propose(db: Session, actor_id: str, user_id: str, action: str, reason: str) -> Report:
    from . import reports, service

    rep = Report(reporter_id=None, source=STAFF_SOURCE, target_kind="user", target_id=user_id, target_user_id=user_id,
                 reason="other", details=reason[:2000], proposed_action=action, proposed_by=actor_id,
                 proposed_at=utcnow(), status=reports.AWAITING)
    db.add(rep)
    db.flush()
    service.audit(db, actor_id, f"staff.propose.{action}", "report", rep.id, {"target_user_id": user_id})
    return rep


def act(db: Session, actor_id: str, actor_is_admin: bool, user_id: str, action: str, reason: str = "") -> dict[str, Any]:
    """Propose or confirm `action` (ban | suspend | unban) on `user_id`. Returns
    {"state": "proposed" | "applied", "report_id", "proposed_by_you": bool}."""
    from . import reports, service

    if action not in ACTIONS:
        raise BadRequest(f"action must be one of {', '.join(ACTIONS)}")
    if user_id == actor_id:
        raise Forbidden("you cannot act on your own account")
    service.serialize(db, f"moderation.staff_action:{user_id}")
    target = db.get(User, user_id)
    if target is None or target.status == "deleted":
        raise NotFound("user not found")
    if target.is_admin and not actor_is_admin:
        raise Forbidden("only an admin can act on an admin account")
    if action == "unban" and target.status != "banned":
        raise Conflict("user is not suspended or banned")
    rep = _expire_stale(db, _pending(db, user_id, action))
    if rep is None:
        rep = _propose(db, actor_id, user_id, action, reason)
        return {"state": "proposed", "report_id": rep.id}
    if rep.proposed_by == actor_id:
        raise Forbidden("a second moderator or an admin must confirm this")
    note = reason or rep.details
    if action == "unban":
        rep.status, rep.resolution, rep.resolution_note = "resolved", "unban", note[:2000]
        rep.resolved_by, rep.resolved_at = actor_id, utcnow()
        service.audit(db, actor_id, "report.resolve.unban", "report", rep.id,
                      {"target_user_id": user_id, "proposed_by": rep.proposed_by})
        service.unban_user(db, user_id, actor_id)
    else:
        reports.resolve(db, rep, actor_id, action, note, actor_is_admin)
    return {"state": "applied", "report_id": rep.id}


def pending_for(db: Session, user_id: str) -> list[dict[str, Any]]:
    """Open staff proposals about a member (for staff tooling)."""
    from . import reports

    rows = db.execute(select(Report).where(Report.source == STAFF_SOURCE, Report.target_user_id == user_id,
                                           Report.status == reports.AWAITING)).scalars().all()
    return [{"report_id": r.id, "action": r.proposed_action, "proposed_at": r.proposed_at} for r in rows]
