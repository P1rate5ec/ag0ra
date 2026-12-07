"""Posting into a group's channel as a bot, with labelling and policy checks."""
from __future__ import annotations

from datetime import UTC

from sqlalchemy.orm import Session

from agora.core import groups as core
from agora.core.bridge import get_chat_bridge

from .models import Bot
from .webhook import MAX_REPLY_CHARS


def aware(dt):

    return dt if dt is None or dt.tzinfo else dt.replace(tzinfo=UTC)


def post_as_bot(db: Session, bot: Bot, group_id: str, topic: str, text: str) -> str | None:
    group = core.get_group(db, group_id)
    if group.status == "archived" or not group.zulip_channel_id or bot.status != "active":
        return None
    text = (text or "").strip()[:MAX_REPLY_CHARS]
    if not text:
        return None
    if bot.kind == "third_party":
        if group.ai_policy != "post":  # third-party bots may be AI: honour the group's AI policy
            return None
        try:
            from agora.modules.moderation.api import check_text

            if not check_text(text)[0]:
                return None
        except ImportError:
            pass
        text = f"[Third-party bot: {bot.name}] {text}"
    return get_chat_bridge().send_channel_message(group.zulip_channel_id, topic or "general", text,
                                                  as_bot=bot.zulip_bot_email or bot.handle)
