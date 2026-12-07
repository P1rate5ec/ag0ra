"""Inbound side of the bridge: chat engine messages become one `chat.message` event, whichever path they came by.

Paths: the chat engine's outgoing webhook (`POST /v1/bridge/zulip/events`, fires only when its bot is @-mentioned or
sent a direct message) and the poller job (`poll_chat`, reads every message the bridge bot can see: every group
channel, since the bridge subscribes itself to each channel it creates). A message seen by both is published once.

`chat.message` payload (the only schema; consumers read these keys):
  message_id, user_id (Agora sender id or None), sender_zulip_id, group_id (Agora group id or None), channel_id
  (engine stream id) or None, conversation_id ("dm:<ids>") or None, topic, text (plain text), timestamp, is_dm,
  mentioned_user_ids (Agora ids, silent mentions included), recipient_user_ids (humans to notify: loud mentions and
  DM participants, never the sender), source ("webhook" | "poll").
Engine ids never leave this module except sender_zulip_id/channel_id. Text is untrusted user text.
"""
from __future__ import annotations

import hmac
import logging
import os
import re
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.config import get_settings
from agora.core.ids import utcnow
from agora.core.models import Group, User

from .mastodon_client import html_to_text
from .models import ChatSeen, Cursor

log = logging.getLogger("agora.bridge.inbound")

_SPAN = re.compile(r"<span\b[^>]*>", re.IGNORECASE)
_HTML = re.compile(r"</?(p|span|a|br|code|pre|div|blockquote)\b", re.IGNORECASE)
_MD_MENTION = re.compile(r"@(_?)\*\*([^*|]+?)(?:\|(\d+))?\*\*")
SEEN_DAYS = 7


# ---- settings (read from the environment until core Settings has them; see docs/ASSUMPTIONS.md)
def zulip_webhook_tokens() -> list[str]:
    """Tokens accepted on the chat webhook: `AGORA_ZULIP_WEBHOOK_TOKEN` (comma separated, for rotation), i.e. the
    token the chat engine generated for the outgoing-webhook bot. Unset: the internal secret (dev only)."""
    raw = os.environ.get("AGORA_ZULIP_WEBHOOK_TOKEN", "")
    toks = [t.strip() for t in raw.split(",") if t.strip()]
    return toks or [get_settings().internal_webhook_secret]


def zulip_webhook_bot_email() -> str:
    """The outgoing-webhook bot (`AGORA_ZULIP_WEBHOOK_BOT_EMAIL`): subscribed to every group channel the bridge makes."""
    return os.environ.get("AGORA_ZULIP_WEBHOOK_BOT_EMAIL", "").strip()


def mastodon_webhook_secret() -> str:
    """`AGORA_MASTODON_WEBHOOK_SECRET`: the secret the feed engine shows for its admin webhook. Unset: internal secret."""
    return os.environ.get("AGORA_MASTODON_WEBHOOK_SECRET", "").strip() or get_settings().internal_webhook_secret


def token_ok(given: str) -> bool:
    return any(hmac.compare_digest(str(given), t) for t in zulip_webhook_tokens())


# ---- normalizing
def _user_by_zulip(db: Session, zulip_ids: list[str]) -> dict[str, User]:
    if not zulip_ids:
        return {}
    rows = db.execute(select(User).where(User.zulip_user_id.in_(zulip_ids))).scalars()
    return {str(u.zulip_user_id): u for u in rows}


def _mentions(db: Session, msg: dict[str, Any]) -> tuple[set[str], set[str]]:
    """(loud, silent) engine user ids mentioned. Prefers rendered HTML (always carries ids), else the markdown."""
    loud: set[str] = set()
    silent: set[str] = set()
    content = str(msg.get("content", ""))
    rendered = msg.get("rendered_content") or (content if _HTML.search(content) else "")
    if rendered:
        for tag in _SPAN.findall(rendered):
            m = re.search(r'data-user-id="([^"*]+)"', tag)
            if m and "user-mention" in tag:
                (silent if "silent" in tag else loud).add(m.group(1))
        return loud, silent
    names: dict[str, bool] = {}
    for is_silent, name, zid in _MD_MENTION.findall(content):
        if zid:
            (silent if is_silent else loud).add(zid)
        else:
            names[name.strip()] = bool(is_silent)
    if names:
        for u in db.execute(select(User).where(User.display_name.in_(list(names)), User.zulip_user_id.is_not(None))).scalars():
            (silent if names.get(u.display_name) else loud).add(str(u.zulip_user_id))
    return loud, silent


def _plain_text(msg: dict[str, Any]) -> str:
    """The poller asks for rendered HTML and the webhook sends raw markdown plus `rendered_content`: use HTML if any."""
    if msg.get("rendered_content"):
        return html_to_text(str(msg["rendered_content"]))
    content = str(msg.get("content", ""))
    return html_to_text(content) if _HTML.search(content) else content.strip()


def normalize_chat_message(db: Session, msg: dict[str, Any], source: str) -> dict[str, Any] | None:
    if not msg or not msg.get("id"):
        return None
    is_dm = msg.get("type") in ("private", "direct")
    sender_z = str(msg.get("sender_id", ""))
    if is_dm:
        dm_ids = sorted({int(r["id"]) for r in msg.get("display_recipient", []) if isinstance(r, dict) and "id" in r})
        channel_id, conversation_id, group_id = None, "dm:" + ",".join(str(i) for i in dm_ids), None
    else:
        dm_ids = []
        channel_id, conversation_id = str(msg.get("stream_id", "")), None
        group_id = db.execute(select(Group.id).where(Group.zulip_channel_id == channel_id)).scalars().first() if channel_id else None
    loud, silent = _mentions(db, msg)
    users = _user_by_zulip(db, sorted({sender_z, *loud, *silent, *(str(i) for i in dm_ids)} - {""}))
    sender = users.get(sender_z)
    sender_id = sender.id if sender else None
    mentioned = [users[z].id for z in sorted(loud | silent) if z in users]
    notify_z = loud | {str(i) for i in dm_ids}
    recipients = [users[z].id for z in sorted(notify_z) if z in users and not users[z].is_agent and users[z].id != sender_id]
    return {"message_id": str(msg["id"]), "user_id": sender_id, "sender_zulip_id": sender_z, "group_id": group_id,
            "channel_id": channel_id, "conversation_id": conversation_id, "topic": msg.get("subject") or msg.get("topic") or None,
            "text": _plain_text(msg), "timestamp": msg.get("timestamp"), "is_dm": is_dm,
            "mentioned_user_ids": mentioned, "recipient_user_ids": recipients, "source": source}


def _first_sighting(db: Session, message_id: str) -> bool:
    if db.execute(select(ChatSeen.id).where(ChatSeen.message_id == message_id)).first():
        return False
    try:
        with db.begin_nested():
            db.add(ChatSeen(message_id=message_id))
            db.flush()
    except IntegrityError:  # the other path recorded it a moment ago
        return False
    return True


def ingest_chat_message(db: Session, msg: dict[str, Any], source: str, ignore_sender_ids: tuple[str, ...] = ()) -> dict[str, Any] | None:
    """Normalize, de-duplicate and publish one engine message. Returns the event payload, or None if skipped."""
    if str(msg.get("sender_id", "")) in {str(i) for i in ignore_sender_ids if i}:
        return None  # the bridge's own posts (no loops)
    ev = normalize_chat_message(db, msg, source)
    if ev is None or not _first_sighting(db, ev["message_id"]):
        return None
    events.publish(db, "chat.message", ev)
    return ev


# ---- cursors and the chat poller
def cursor(db: Session, name: str) -> Cursor:
    row = db.execute(select(Cursor).where(Cursor.name == name)).scalar_one_or_none()
    if row is None:
        row = Cursor(name=name, value="")
        db.add(row)
        db.flush()
    return row


def poll_chat(db: Session, page: int = 200, max_pages: int = 10) -> int:
    """Job: publish `chat.message` for every new message the bridge bot can see. Returns how many were published.

    The first run only records where history ends (old messages are not replayed). Bridges without
    `messages_after` (the in-memory fake) are skipped."""
    from agora.core.bridge import get_chat_bridge

    chat = get_chat_bridge()
    fetch = getattr(chat, "messages_after", None)
    if fetch is None:
        return 0
    me = getattr(chat, "bot_user_id", lambda: "")()
    cur = cursor(db, "chat")
    if not cur.value:
        last = fetch(None, 1)
        cur.value = str(last[-1]["id"]) if last else "0"
        db.flush()
        return 0
    n = 0
    for _ in range(max_pages):
        msgs = fetch(cur.value, page)
        for m in msgs:
            if ingest_chat_message(db, m, "poll", ignore_sender_ids=(me,)):
                n += 1
            cur.value = str(m["id"])
        db.flush()
        if len(msgs) < page:
            break
    db.execute(delete(ChatSeen).where(ChatSeen.created_at < utcnow() - timedelta(days=SEEN_DAYS)))
    return n
