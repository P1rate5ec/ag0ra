"""Functions other modules may call."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import mail, service
from .models import NotificationItem, NotificationPreference, PushDevice


def unread_count(db: Session, user_id: str) -> int:
    return service.unread_count(db, user_id)


def export_user_data(db: Session, user_id: str) -> dict:
    """Everything stored about the user here (push tokens are redacted to a short suffix)."""
    items = db.execute(select(NotificationItem).where(NotificationItem.user_id == user_id)
                       .order_by(NotificationItem.created_at)).scalars().all()
    prefs = db.execute(select(NotificationPreference).where(NotificationPreference.user_id == user_id)).scalar_one_or_none()
    devices = db.execute(select(PushDevice).where(PushDevice.user_id == user_id)).scalars().all()
    return {
        "notifications": [{"id": i.id, "kind": i.kind, "title": i.title, "body": i.body, "data": i.data,
                           "source": i.source, "read_at": i.read_at.isoformat() if i.read_at else None,
                           "created_at": i.created_at.isoformat()} for i in items],
        "preferences": None if prefs is None else {
            "kinds": prefs.kinds, "quiet_start": prefs.quiet_start, "quiet_end": prefs.quiet_end,
            "timezone": prefs.timezone, "push_include_body": prefs.push_include_body,
            "paused_until": prefs.paused_until.isoformat() if prefs.paused_until else None,
            "email_include_body": prefs.email_include_body, "email_opt_out": prefs.email_opt_out},
        "devices": [{"platform": d.platform, "app_version": d.app_version, "token_suffix": d.token[-6:],
                     "registered_at": d.created_at.isoformat()} for d in devices],
    }


def process_outbox(db: Session) -> dict[str, int]:
    """Job function (every minute): send due pushes and due e-mails (security notices, digests, retries)."""
    stats = service.process_outbox(db, durable=True)  # commits per row inside the worker (claims, then results)
    stats.update({f"email_{k}": v for k, v in mail.process_email_outbox(db, durable=True).items()})
    return stats


def send_digests(db: Session, now=None) -> dict[str, int]:
    """Job function (hourly): queue each member's daily e-mail digest (sent by process_outbox)."""
    return mail.send_digests(db, now=now)


def prune_items(db: Session, now=None) -> dict[str, int]:
    """Job (daily): notification retention and clearing of legacy stored chat text (audit N12)."""
    return service.prune_items(db, now=now)


PERIODIC_JOBS = [("notifications.email_digest", send_digests, 3600), ("notifications.prune_items", prune_items, 86400)]


def recent(db: Session, user_id: str, limit: int = 20, unread_only: bool = False) -> list[dict]:
    """The member's newest in-app notifications (for agent tools): kind, title, read_at, created_at, and `data`
    holding only the non-content ids an agent can act on (approval_id, task_id) when present, never other fields."""
    q = select(NotificationItem).where(NotificationItem.user_id == user_id)
    if unread_only:
        q = q.where(NotificationItem.read_at.is_(None))
    rows = db.execute(q.order_by(NotificationItem.created_at.desc()).limit(max(1, min(limit, 100)))).scalars().all()
    return [{"kind": i.kind, "title": i.title, "read_at": i.read_at.isoformat() if i.read_at else None,
             "created_at": i.created_at.isoformat(), "data": _agent_ids(i.data)} for i in rows]


AGENT_IDS = ("approval_id", "task_id")


def _agent_ids(data: object) -> dict[str, str]:
    if not isinstance(data, dict):
        return {}
    return {k: data[k] for k in AGENT_IDS if isinstance(data.get(k), str)}


def forget_push_devices(db: Session, user_id: str) -> int:
    """"Sign out everywhere" (third-pass audit N6): drop every push registration of the member, so a lost phone or a
    shared browser stops getting their notifications. Each app registers again at its next sign-in."""
    from sqlalchemy import delete

    n = db.execute(delete(PushDevice).where(PushDevice.user_id == user_id)
                   .execution_options(synchronize_session=False)).rowcount or 0
    db.flush()
    return int(n)
