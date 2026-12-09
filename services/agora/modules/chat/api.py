"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import links, service
from .models import ReadMarker


def conversation_link(db: Session, user_id: str, conversation_id: str) -> dict[str, Any] | None:
    """{"narrow", "url"} of a conversation the member is in (e.g. for a notification), else None. No engine call."""
    from agora.core.models import User

    user = db.get(User, user_id)
    if user is None or not service.is_participant(db, user, conversation_id):
        return None
    members = service._dm_members(conversation_id)
    narrow = links.dm_narrow(members, user.zulip_user_id) if members is not None else links.channel_narrow(conversation_id)
    return {"narrow": narrow, "url": links.absolute(narrow)}


def unread_total(db: Session, user_id: str) -> int:
    """Unread chat messages over the member's conversations (reads the engine)."""
    return int(service.list_conversations(db, user_id)["total_unread"])


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    rows = db.scalars(select(ReadMarker).where(ReadMarker.user_id == user_id)).all()
    return {"read_markers": [{"conversation_id": r.conversation_id, "message_id": r.message_id,
                              "updated_at": r.updated_at.isoformat() if r.updated_at else None} for r in rows]}
