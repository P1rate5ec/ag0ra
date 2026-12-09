"""The only chat state Agora keeps: per member and conversation, the last message the member has seen (an engine
message id). Never message text."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin
from agora.core.ids import utcnow


class ReadMarker(Base, IdMixin):
    __tablename__ = "chat_read_markers"
    __table_args__ = (UniqueConstraint("user_id", "conversation_id", name="uq_chat_read_marker"),)

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    # channel id (group chat) or "dm:<sorted engine user ids>"
    conversation_id: Mapped[str] = mapped_column(String(200))
    message_id: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
