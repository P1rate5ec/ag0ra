"""chat.message -> the sender has read the conversation up to their own message; user.deleted -> drop markers."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import service
from .models import ReadMarker


@subscribe("chat.message")
def on_chat_message(db: Session, p: dict[str, Any]) -> None:
    """Replying in the chat app (not through Agora) still clears the unread count. Ids only, no text."""
    uid, mid = p.get("user_id"), p.get("message_id")
    cid = p.get("conversation_id") or p.get("channel_id")
    if uid and mid and cid:
        service.set_marker(db, str(uid), str(cid), str(mid))


@subscribe("user.deleted")
def on_user_deleted(db: Session, p: dict[str, Any]) -> None:
    if p.get("user_id"):
        db.execute(delete(ReadMarker).where(ReadMarker.user_id == p["user_id"]))
        db.flush()
