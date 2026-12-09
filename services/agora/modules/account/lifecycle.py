"""Privacy toggles, deactivation, deletion with a 30-day grace period. Callers own the transaction (flush only).

Optional bridge methods (looked up with getattr; absence is fine):
- chat: `update_user_settings(zulip_user_id, {"presence_enabled": bool, "send_read_receipts": bool})`
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.bridge import get_chat_bridge
from agora.core.errors import BadRequest, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from . import remote, service
from .models import AccountLifecycle, AccountPrivacy

log = logging.getLogger("agora.account.lifecycle")
GRACE = timedelta(days=30)
PRIVACY_FLAGS = ("discoverable_by_email", "search_engine_indexing", "show_online_status", "read_receipts")
PRIVACY_DEFAULTS = {"discoverable_by_email": False, "search_engine_indexing": False,
                    "show_online_status": True, "read_receipts": True}


def _aware(dt: datetime | None) -> datetime | None:
    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


# ---- privacy ---------------------------------------------------------------------------------

def _privacy_row(db: Session, user_id: str) -> AccountPrivacy | None:
    return db.execute(select(AccountPrivacy).where(AccountPrivacy.user_id == user_id)).scalar_one_or_none()


def privacy_prefs(db: Session, user_id: str) -> dict[str, bool]:
    row = _privacy_row(db, user_id)
    return dict(PRIVACY_DEFAULTS) if row is None else {f: bool(getattr(row, f)) for f in PRIVACY_FLAGS}


def update_privacy(db: Session, user_id: str, changes: dict[str, bool | None]) -> dict[str, Any]:
    row = _privacy_row(db, user_id)
    if row is None:
        row = AccountPrivacy(user_id=user_id, **PRIVACY_DEFAULTS)
        db.add(row)
    for f in PRIVACY_FLAGS:
        if changes.get(f) is not None:
            setattr(row, f, bool(changes[f]))
    db.flush()
    prefs = privacy_prefs(db, user_id)
    out: dict[str, Any] = {**prefs, "chat_applied": _push_chat_settings(db, user_id, prefs)}
    events.publish(db, "account.privacy_changed", {"user_id": user_id, **prefs})
    return out


def _push_chat_settings(db: Session, user_id: str, prefs: dict[str, bool]) -> bool:
    """Apply online status and read receipts in the chat engine when the bridge can; never fails the request."""
    user = db.get(User, user_id)
    fn = getattr(get_chat_bridge(), "update_user_settings", None)
    if user is None or not user.zulip_user_id or fn is None:
        return False
    try:
        fn(user.zulip_user_id, {"presence_enabled": prefs["show_online_status"],
                                "send_read_receipts": prefs["read_receipts"]})
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("chat settings update failed: %s", type(exc).__name__)
        return False


# ---- deactivate / reactivate -----------------------------------------------------------------

def _lifecycle(db: Session, user_id: str, create: bool = False) -> AccountLifecycle | None:
    row = db.execute(select(AccountLifecycle).where(AccountLifecycle.user_id == user_id)).scalar_one_or_none()
    if row is None and create:
        row = AccountLifecycle(user_id=user_id)
        db.add(row)
        db.flush()
    return row


def state(db: Session, user_id: str) -> dict[str, Any]:
    row = _lifecycle(db, user_id)
    dea, sched = (row.deactivated_at, row.deletion_scheduled_at) if row else (None, None)
    return {"deactivated_at": _aware(dea).isoformat() if dea else None,
            "deletion_scheduled_at": _aware(sched).isoformat() if sched else None}


def _user(db: Session, user_id: str) -> User:
    user = db.get(User, user_id)
    if user is None or user.status == "deleted":
        raise NotFound("account not found")
    return user


def deactivate(db: Session, user_id: str, now: datetime | None = None) -> dict[str, Any]:
    """Hide the account: status "deactivated" (profile hidden, out of matching), chat user deactivated, feed account
    suspended. Signing in again offers only reactivation."""
    user = _user(db, user_id)
    if user.status == "deactivated":
        return state(db, user_id)
    if user.status not in ("active", "pending"):
        raise BadRequest(f"a {user.status} account cannot be deactivated")
    row = _lifecycle(db, user_id, create=True)
    assert row is not None
    row.prior_status, row.deactivated_at = user.status, now or utcnow()
    user.status = "deactivated"
    db.flush()
    service.deactivate_everywhere(db, user)
    events.publish(db, "user.deactivated", {"user_id": user_id})
    return {**state(db, user_id), "engines": remote.status(db, user_id)}


def reactivate(db: Session, user_id: str) -> dict[str, Any]:
    """Undo deactivation, and cancel a scheduled deletion."""
    user = _user(db, user_id)
    row = _lifecycle(db, user_id)
    if user.status != "deactivated":
        raise BadRequest("this account is not deactivated")
    user.status = row.prior_status if row and row.prior_status in ("active", "pending") else "active"
    if row is not None:
        row.deactivated_at = row.deletion_scheduled_at = None
    db.flush()
    service.reactivate_everywhere(db, user)
    events.publish(db, "user.reactivated", {"user_id": user_id})
    return {"status": user.status, **state(db, user_id), "engines": remote.status(db, user_id)}


# ---- deletion with grace ---------------------------------------------------------------------

def schedule_deletion(db: Session, user_id: str, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    user = _user(db, user_id)
    if user.status != "deactivated":
        deactivate(db, user_id, now)
    row = _lifecycle(db, user_id, create=True)
    assert row is not None
    if row.deletion_scheduled_at is None:
        row.deletion_scheduled_at = now + GRACE
    db.flush()
    at = _aware(row.deletion_scheduled_at)
    assert at is not None
    events.publish(db, "account.deletion_scheduled", {"user_id": user_id, "at": at.isoformat()})
    _notify(db, user_id, "security.deletion_scheduled", "Your Agora account will be deleted",
            f"Your account is deactivated and will be deleted on {at.date().isoformat()}. "
            "Sign in before then and choose Keep my account to cancel.")
    return {"deleted": False, "scheduled": True, **state(db, user_id)}


def cancel_deletion(db: Session, user_id: str) -> dict[str, Any]:
    row = _lifecycle(db, user_id)
    if row is None or row.deletion_scheduled_at is None:
        raise BadRequest("no deletion is scheduled")
    out = reactivate(db, user_id)
    _notify(db, user_id, "security.deletion_cancelled", "Your Agora account will not be deleted",
            "You cancelled the scheduled deletion. Your account is active again.")
    return out


def perform_due_deletions(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Job (hourly): delete accounts whose grace period ended."""
    now = now or utcnow()
    rows = db.execute(select(AccountLifecycle).where(AccountLifecycle.deletion_scheduled_at.is_not(None),
                                                     AccountLifecycle.deletion_scheduled_at <= now)).scalars().all()
    done = 0
    for row in rows:
        user = db.get(User, row.user_id)
        if user is not None and user.status != "deleted" and service.delete_account(db, row.user_id, source="scheduled"):
            done += 1
        else:
            row.deletion_scheduled_at = None
    db.flush()
    return {"deleted": done}


def forget(db: Session, user_id: str) -> None:
    for model in (AccountPrivacy, AccountLifecycle):
        for row in db.execute(select(model).where(model.user_id == user_id)).scalars():
            db.delete(row)
    db.flush()


def _notify(db: Session, user_id: str, kind: str, title: str, body: str) -> None:
    try:
        from agora.core.notify import notify

        notify(db, user_id, kind, title, body)
    except Exception:  # noqa: BLE001 - a notice must never block the account action
        log.warning("could not notify %s", kind)
