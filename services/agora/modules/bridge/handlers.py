"""Event subscriptions: moderation removals reach the chat and feed engines."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.events import subscribe
from agora.core.models import User

log = logging.getLogger("agora.bridge.handlers")


@subscribe("moderation.content_removed")
def on_content_removed(db: Session, p: dict[str, Any]) -> None:
    """kind chat_message: delete the engine message (the bridge bot is a realm admin). kind feed_status: delete the
    status with its author's own token (the feed engine has no admin delete for a single status), else the admin
    call. Failures are logged and published as `bridge.removal_failed` so staff can finish by hand."""
    kind, target = p.get("kind"), str(p.get("target_id") or "")
    if not target or kind not in ("chat_message", "feed_status"):
        return
    try:
        if kind == "chat_message":
            get_chat_bridge().delete_message(target)
        else:
            social = get_social_bridge()
            author = db.get(User, p["user_id"]) if p.get("user_id") else None
            account = author.mastodon_account_id if author else None
            if not account:
                st = social.get_status(target)
                account = st.get("account_id") if st else None
            social.delete_status(target, account_id=account or None)
    except Exception as exc:  # noqa: BLE001 - never break the moderator's resolve call
        log.warning("engine removal failed for %s (%s)", kind, type(exc).__name__)
        from agora.core import events

        events.publish(db, "bridge.removal_failed", {"kind": kind, "target_id": target, "error": type(exc).__name__})
