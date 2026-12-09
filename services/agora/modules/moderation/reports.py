"""Report targets and resolution rules (third-pass audit N11).

- Who a report is about is decided by the server from the reported object, never by the reporter:
  user/profile/agent -> that account (it must exist); feed_status -> the post's author, read from the feed engine;
  chat_message, group, other -> no target until a moderator sets one after looking at the content (`target_set_by`).
  The id a reporter names is kept as `claimed_user_id`: shown to staff as unverified, never acted on.
- A staff member cannot act (other than dismiss) on a report they filed, or on a report about themselves.
- Suspend and ban take two people: the first staff member proposes (status `awaiting_second`), a different staff member
  confirms. Neither may be the reporter or the subject. Only an admin can confirm a suspension or ban of an admin.
- Every step is written to the moderation audit log (and the routes add the staff audit log).
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from agora.core.bridge import get_social_bridge
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from .models import Report

log = logging.getLogger("agora.moderation.reports")

USER_KINDS = ("user", "profile", "agent")
TWO_PERSON = ("suspend", "ban")
AWAITING = "awaiting_second"


def bind_target(db: Session, kind: str, target_id: str) -> str | None:
    """The account a report is about, derived on the server. NotFound when a user report names no real account."""
    if kind in USER_KINDS:
        if db.get(User, target_id) is None:
            raise NotFound("not found")
        return target_id
    if kind == "feed_status":
        try:
            status = get_social_bridge().get_status(target_id)
        except Exception:  # noqa: BLE001 - engine down: keep the report, a moderator binds it later
            log.warning("feed status lookup failed for a report")
            return None
        acct = str((status or {}).get("account_id") or ((status or {}).get("account") or {}).get("id") or "")
        if not acct:
            return None
        from sqlalchemy import select

        return db.execute(select(User.id).where(User.mastodon_account_id == acct)).scalar_one_or_none()
    return None


def _is_admin(db: Session, user_id: str | None) -> bool:
    u = db.get(User, user_id) if user_id else None
    return bool(u and u.is_admin)


def resolve(db: Session, rep: Report, actor_id: str, action: str, note: str = "", actor_is_admin: bool = False,
            target_user_id: str | None = None) -> Report:
    from . import service

    if rep.status == "resolved":
        raise Conflict("already resolved")
    if action != "dismiss":
        if rep.reporter_id and rep.reporter_id == actor_id:
            raise Forbidden("another moderator must act on a report you filed")
        if target_user_id and target_user_id != rep.target_user_id:
            if rep.target_user_id:
                raise BadRequest("this report's target was set from the reported content and cannot be changed")
            if db.get(User, target_user_id) is None:
                raise NotFound("user not found")
            rep.target_user_id, rep.target_set_by = target_user_id, actor_id
            service.audit(db, actor_id, "report.set_target", "report", rep.id, {"target_user_id": target_user_id})
        if not rep.target_user_id:
            raise BadRequest("this report has no target user to act on")
        if rep.target_user_id == actor_id:
            raise Forbidden("you cannot act on a report about yourself")
    if action in TWO_PERSON:
        if _is_admin(db, rep.target_user_id) and not actor_is_admin:
            raise Forbidden("only an admin can suspend or ban an admin")
        if rep.proposed_action is None or rep.status != AWAITING:
            rep.proposed_action, rep.proposed_by, rep.proposed_at, rep.status = action, actor_id, utcnow(), AWAITING
            service.audit(db, actor_id, f"report.propose.{action}", "report", rep.id, {"target_user_id": rep.target_user_id})
            db.flush()
            return rep
        if actor_id == rep.proposed_by:
            raise Forbidden("a second moderator or an admin must confirm this")
    return service.apply_resolution(db, rep, actor_id, action, note)
