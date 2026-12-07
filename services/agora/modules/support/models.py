"""Support tables: tickets and their message threads. Signed-out tickets keep an email and a keyed hash of the
sender's network prefix (for rate limiting); never the raw IP."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, TimestampMixin


class Ticket(Base, IdMixin, TimestampMixin):
    __tablename__ = "support_tickets"

    user_id: Mapped[str | None] = mapped_column(String(64), index=True)  # None = signed-out contact
    contact_email: Mapped[str | None] = mapped_column(String(254))  # signed-out only
    source: Mapped[str] = mapped_column(String(16), default="member")  # member | signed_out
    sender_key: Mapped[str | None] = mapped_column(String(64), index=True)  # HMAC of IP prefix, signed-out only
    category: Mapped[str] = mapped_column(String(24), index=True)
    privacy_kind: Mapped[str | None] = mapped_column(String(24))  # access | correct | delete | withdraw_consent
    subject: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open | waiting | closed
    due_by: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # privacy requests
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Message(Base, IdMixin, TimestampMixin):
    __tablename__ = "support_messages"

    ticket_id: Mapped[str] = mapped_column(String(64), index=True)
    author_id: Mapped[str | None] = mapped_column(String(64))  # None = signed-out sender
    from_staff: Mapped[bool] = mapped_column(Boolean, default=False)
    body: Mapped[str] = mapped_column(Text)
