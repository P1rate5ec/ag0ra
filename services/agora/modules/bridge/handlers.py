"""Event subscriptions: moderation removals reach the chat and feed engines (through the side-effect outbox)."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.bridge import get_chat_bridge, get_social_bridge
from agora.core.events import subscribe
from agora.core.models import User

log = logging.getLogger("agora.bridge.handlers")

REMOVE_CONTENT = "bridge.remove_content"


def removal_key(kind: str, target_id: str) -> str:
    return f"{REMOVE_CONTENT}:{kind}:{target_id}"


@subscribe("moderation.content_removed")
def on_content_removed(db: Session, p: dict[str, Any]) -> None:
    """Queue the engine removal in the moderator's transaction (audit M12). It runs after the commit and is retried
    with backoff by the worker (`core.run_side_effects`) until the engine confirms; rows that keep failing become
    dead letters staff can see. A rolled-back resolve queues nothing."""
    kind, target = p.get("kind"), str(p.get("target_id") or "")
    if not target or kind not in ("chat_message", "feed_status"):
        return
    sideeffects.enqueue(db, REMOVE_CONTENT, {"kind": kind, "target_id": target, "user_id": p.get("user_id")},
                        key=removal_key(str(kind), target))


@sideeffects.handler(REMOVE_CONTENT)
def apply_removal(db: Session, p: dict[str, Any]) -> None:
    """kind chat_message: delete the engine message (the bridge bot is a realm admin). kind feed_status: delete the
    status with its author's own token (the feed engine has no admin delete for a single status), else the admin
    call. Idempotent: both clients treat "already gone" as success. Raises on engine failure (retried)."""
    kind, target = p.get("kind"), str(p.get("target_id") or "")
    try:
        if kind == "chat_message":
            get_chat_bridge().delete_message(target)
        elif kind == "feed_status":
            social = get_social_bridge()
            author = db.get(User, p["user_id"]) if p.get("user_id") else None
            account = author.mastodon_account_id if author else None
            if not account:
                st = social.get_status(target)
                account = st.get("account_id") if st else None
            social.delete_status(target, account_id=account or None)
    except Exception as exc:
        log.warning("engine removal failed for %s (%s); will retry", kind, type(exc).__name__)
        raise
