"""Direct messages between a member and a bot.

The chat engine's realm lets only administrators start a direct message, and every DM must include one
(`bridge/realm_policy.py`), so members cannot open a DM with a bot in the chat engine itself. Instead a member asks
Agora (`POST /v1/bots/{bot_id}/dm`): Agora checks that the member may use the bot and opens, through the bridge bot,
a conversation with exactly the member, the bot and the bridge bot. Opening it again returns the same conversation.
Inbound `chat.message` events in that conversation are routed to the bot as a DM (`dispatch_dm`).
Bots are never added to the engine's DM groups: a member could then start a group DM with a bot plus another
member and go around connect requests.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core import groups as core
from agora.core.bridge import get_chat_bridge
from agora.core.errors import Conflict, Forbidden, NotFound
from agora.core.ids import utcnow
from agora.core.models import User

from . import crypto, webhook
from .mentions import addressed_bot
from .models import Bot, BotCall, BotDm, BotInstall
from .webhook import MAX_REPLY_CHARS

_CMD = re.compile(r"^/([a-z0-9_-]{1,32})(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)


def _blocked(db: Session, a: str, b: str) -> bool:
    try:
        from agora.modules.moderation.api import is_blocked
    except ImportError:
        return False
    return bool(is_blocked(db, a, b))


def can_use(db: Session, user_id: str, bot: Bot) -> bool:
    """The same visibility as elsewhere: a public bot (bot directory), the member's own bot, or a bot installed in a
    group the member belongs to. Never a bot whose owner is blocked either way, never a disabled bot."""
    if bot.status != "active":
        return False
    if bot.owner_user_id and bot.owner_user_id != user_id and _blocked(db, user_id, bot.owner_user_id):
        return False
    if bot.is_public or bot.owner_user_id == user_id:
        return True
    gids = db.execute(select(BotInstall.group_id).where(BotInstall.bot_id == bot.id)).scalars().all()
    return any(core.is_member(db, gid, user_id) for gid in gids)


def _intro(bot: Bot) -> str:
    if bot.kind == "third_party":
        return (f"Direct messages with {bot.name}, a third-party bot (not run by Agora). What you write here is sent "
                f"to the bot owner's server. Write a message or a command such as /help.")
    return f"Direct messages with {bot.name} (Agora built-in bot)."


def view(row: BotDm, bot: Bot, created: bool) -> dict[str, Any]:
    from .service import public_view

    return {"conversation_id": row.conversation_id, "bot": public_view(bot), "created": created}


def open_bot_dm(db: Session, user_id: str, bot_id: str) -> dict[str, Any]:
    """Open (or return) the member's DM with a bot. Idempotent per (member, bot)."""
    user = db.get(User, user_id)
    if user is None or user.is_agent:
        raise Forbidden("only members can message bots directly")
    bot = db.get(Bot, bot_id)
    if bot is None or not can_use(db, user_id, bot):
        raise NotFound("bot not found")
    q = select(BotDm).where(BotDm.bot_id == bot.id, BotDm.user_id == user_id)
    row = db.execute(q).scalar_one_or_none()
    if row is not None:
        return view(row, bot, created=False)
    if not user.zulip_user_id or not bot.zulip_bot_user_id:
        raise Conflict("chat account not ready yet; try again in a minute")
    # Real engine: the id is "dm:<sorted participant ids>", so a retry after a lost commit reopens the same one.
    cid = get_chat_bridge().open_dm([str(user.zulip_user_id), str(bot.zulip_bot_user_id)], _intro(bot))
    row = BotDm(bot_id=bot.id, user_id=user_id, conversation_id=cid)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:  # a parallel request stored it first
        row = db.execute(q).scalar_one()
        return view(row, bot, created=False)
    return view(row, bot, created=True)


def my_bot_dms(db: Session, user_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(BotDm, Bot).join(Bot, Bot.id == BotDm.bot_id).where(BotDm.user_id == user_id)).all()
    return [view(r, b, created=False) for r, b in rows if can_use(db, user_id, b)]


def _send(db: Session, bot: Bot, conversation_id: str, text: str) -> str | None:
    text = (text or "").strip()[:MAX_REPLY_CHARS]
    if not text or bot.status != "active":
        return None
    if bot.kind == "third_party":
        try:
            from agora.modules.moderation.api import check_text

            if not check_text(text)[0]:
                return None
        except ImportError:
            pass
        text = f"[Third-party bot: {bot.name}] {text}"
    return get_chat_bridge().send_dm(conversation_id, text, as_bot=bot.zulip_bot_email or bot.handle)


def _builtin_reply(db: Session, bot: Bot, user_id: str) -> str:
    cmds = ", ".join(f"/{c}" for c in (bot.commands or [])) or "its commands"
    from agora.core.models import Group

    gids = db.execute(select(BotInstall.group_id).where(BotInstall.bot_id == bot.id)).scalars().all()
    names = [g.name for gid in gids if core.is_member(db, gid, user_id) and (g := db.get(Group, gid)) is not None][:5]
    where = f" It is installed in: {', '.join(names)}." if names else " Ask a group admin to add it to your group."
    return f"{bot.name} works inside group chats: use {cmds} in a group's chat.{where}"


def dispatch_dm(db: Session, payload: dict[str, Any], now: datetime | None = None) -> bool:
    """Route a `chat.message` in a member-bot DM to that bot. Returns True if the bot was invoked."""
    cid = payload.get("conversation_id")
    if not payload.get("is_dm") or not cid:
        return False
    row = db.execute(select(BotDm).where(BotDm.conversation_id == str(cid))).scalars().first()
    if row is None:
        return False
    sender = db.get(User, payload.get("user_id") or "")
    if sender is None or sender.is_agent or sender.id != row.user_id:
        return False  # the bot's own replies (no Agora user) and anyone else are ignored: no loops
    bot = db.get(Bot, row.bot_id)
    text = (payload.get("text") or "").strip()
    if bot is None or not text or not can_use(db, sender.id, bot):
        return False
    if (hit := addressed_bot(text, [bot])) is not None:
        text = hit[1]
    if bot.kind == "builtin":
        _send(db, bot, row.conversation_id, _builtin_reply(db, bot, sender.id))
        return True
    return _call_third_party_dm(db, bot, row, sender, payload, text, now or utcnow())


def _call_third_party_dm(db: Session, bot: Bot, row: BotDm, sender: User, payload: dict[str, Any], text: str,
                         now: datetime) -> bool:
    from .service import _rate_ok, agents_paused

    rate_key = f"dm:{row.id}"[:64]
    if agents_paused(db):  # third-pass N15
        return False
    if not bot.webhook_url or not bot.webhook_secret_enc or not _rate_ok(db, bot, rate_key, now):
        return False
    db.add(BotCall(bot_id=bot.id, group_id=rate_key, at=now))
    command, args = None, text
    if (m := _CMD.match(text)):
        command, args = m.group(1).lower(), (m.group(2) or "").strip()
    body = {"version": 1, "bot": {"id": bot.id, "handle": bot.handle}, "group": None, "direct_message": True,
            "message": {"id": payload.get("message_id"), "topic": None, "text": text[:4000],
                        "sender": {"id": sender.id, "display_name": sender.display_name}},
            "command": command, "args": args[:4000], "sent_at": now.isoformat()}
    reply = webhook.deliver(webhook.get_webhook_client(), bot.webhook_url, crypto.decrypt(bot.webhook_secret_enc), body)
    out = reply.get("reply") if reply else None
    if isinstance(out, str) and out.strip():
        _send(db, bot, row.conversation_id, out)
    return True
