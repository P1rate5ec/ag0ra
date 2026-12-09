"""Periodic bridge jobs (discovered by agora.jobs through PERIODIC_JOBS)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.models import Group

from .feed_poll import poll_feed_notifications
from .inbound import poll_chat
from .realm_policy import JOB_SECONDS
from .realm_policy import job as chat_realm_policy


def subscribe_webhook_bot(db: Session) -> int:
    """Backfill: the outgoing-webhook bot joins every existing group channel (new ones get it at creation)."""
    from agora.core.bridge import get_chat_bridge

    fn = getattr(get_chat_bridge(), "subscribe_webhook_bot", None)
    if fn is None:
        return 0
    ids = [c for c in db.execute(select(Group.zulip_channel_id).where(Group.zulip_channel_id.is_not(None),
                                                                       Group.status != "archived")).scalars() if c]
    return int(fn(ids))


PERIODIC_JOBS = [
    ("bridge.poll_chat", poll_chat, 0),  # every worker pass (default 30 s)
    ("bridge.poll_feed_notifications", poll_feed_notifications, 60),
    ("bridge.subscribe_webhook_bot", subscribe_webhook_bot, 3600),
    ("bridge.chat_realm_policy", chat_realm_policy, JOB_SECONDS),  # re-check, re-apply, alert staff (audit C3)
]
