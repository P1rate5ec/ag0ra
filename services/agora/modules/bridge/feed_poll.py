"""Feed engine -> Agora: poll each linked member's own notifications and publish `feed.notification`.

The unmodified feed engine has no per-user webhook (its admin webhooks cover accounts, statuses and reports, not
follows or mentions of a given member), and web push needs a browser-style subscription. Polling the member's
notifications with the per-user token Agora already stores (DbTokenStore) needs nothing on the engine side.

`feed.notification` payload: {id, user_id, type ("follow" | "mention" | "favourite" | "reblog"), from_user_id|None, from_account_id, from_acct,
status_id|None, url, text (untrusted, mentions only), created_at}.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.ids import utcnow
from agora.core.models import User

from .http import BridgeError
from .inbound import cursor
from .models import MastodonToken

log = logging.getLogger("agora.bridge.feed_poll")
TYPES = ("follow", "mention", "favourite", "reblog")  # likes and reposts of the member's posts too
FIRST_POLL_WINDOW = timedelta(days=1)  # at a member's first poll, only recent notifications are replayed


def _recent(created_at: str | None, now: datetime) -> bool:
    if not created_at:
        return False
    try:
        at = datetime.fromisoformat(created_at)
    except ValueError:
        return False
    return at.replace(tzinfo=at.tzinfo or UTC) >= now - FIRST_POLL_WINDOW


def _linked_members(db: Session) -> list[tuple[str, str]]:
    """(user id, feed account id) of every active member whose feed token Agora holds."""
    linked = set(db.execute(select(MastodonToken.account_id)).scalars())
    if not linked:
        return []
    rows = db.execute(select(User.id, User.mastodon_account_id).where(
        User.mastodon_account_id.in_(linked), User.status == "active", User.is_agent.is_(False))).all()
    return [(uid, str(acc)) for uid, acc in rows]


def poll_member(db: Session, social: Any, user_id: str, account_id: str, now: datetime) -> int:
    cur = cursor(db, f"feed:{account_id}")
    first = not cur.value
    items = social.notifications(account_id, since_id=cur.value or None, types=TYPES)
    if not items:
        return 0
    actors = {a for a in (n["account_id"] for n in items) if a}
    by_acc = dict(db.execute(select(User.mastodon_account_id, User.id).where(User.mastodon_account_id.in_(actors))).all()) if actors else {}
    n_pub = 0
    for n in sorted(items, key=lambda x: int(x["id"]) if str(x["id"]).isdigit() else 0):  # oldest first
        if n["type"] not in TYPES or (first and not _recent(n.get("created_at"), now)):
            continue
        events.publish(db, "feed.notification", {
            "id": n["id"], "user_id": user_id, "type": n["type"], "from_user_id": by_acc.get(n["account_id"]),
            "from_account_id": n["account_id"], "from_acct": n.get("acct", ""), "status_id": n.get("status_id"),
            "url": n.get("url", ""), "text": n.get("text", "") if n["type"] == "mention" else "",
            "created_at": n.get("created_at")})
        n_pub += 1
    cur.value = max((str(n["id"]) for n in items), key=lambda x: (len(x), x))
    db.flush()
    return n_pub


def poll_feed_notifications(db: Session, now: datetime | None = None) -> int:
    """Job: publish `feed.notification` for new follows, mentions, likes and reposts of every linked member. Returns the count.
    Bridges without `notifications` (the in-memory fake) are skipped."""
    from agora.core.bridge import get_social_bridge

    social = get_social_bridge()
    if getattr(social, "notifications", None) is None:
        return 0
    now = now or utcnow()
    total = 0
    for user_id, account_id in _linked_members(db):
        try:
            total += poll_member(db, social, user_id, account_id, now)
        except BridgeError as exc:  # revoked token, engine down: try again next run
            log.warning("feed notifications poll failed for one member (%s)", exc.status)
    return total
