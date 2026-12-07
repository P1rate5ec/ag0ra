"""Outside Ear tables. Free text (situation, named parties, messages, thanks) is encrypted at rest (crypto.py)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Adviser(Base, IdMixin, TimestampMixin):
    __tablename__ = "outsideear_advisers"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    topics: Mapped[list] = mapped_column(JSONType, default=list)
    monthly_capacity: Mapped[int] = mapped_column(Integer, default=2)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class EarRequest(Base, IdMixin, TimestampMixin):
    __tablename__ = "outsideear_requests"

    requester_id: Mapped[str] = mapped_column(String(64), index=True)
    topics: Mapped[str] = mapped_column(String(500), default="")
    situation_enc: Mapped[str] = mapped_column(Text)
    named_parties_enc: Mapped[str] = mapped_column(Text)  # never returned by any route
    status: Mapped[str] = mapped_column(String(16), default="matching")  # matching | matched | no_match | closed


class Offer(Base, IdMixin, TimestampMixin):
    __tablename__ = "outsideear_offers"

    request_id: Mapped[str] = mapped_column(String(64), index=True)
    adviser_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | accepted | passed | withdrawn


class Conversation(Base, IdMixin, TimestampMixin):
    __tablename__ = "outsideear_conversations"

    request_id: Mapped[str] = mapped_column(String(64), index=True)
    requester_id: Mapped[str] = mapped_column(String(64), index=True)
    adviser_id: Mapped[str] = mapped_column(String(64), index=True)
    requester_pid: Mapped[str] = mapped_column(String(40))
    adviser_pid: Mapped[str] = mapped_column(String(40))
    requester_persona: Mapped[dict] = mapped_column(JSONType, default=dict)
    adviser_persona: Mapped[dict] = mapped_column(JSONType, default=dict)
    month: Mapped[str] = mapped_column(String(7), index=True)  # YYYY-MM, for adviser capacity
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EarMessage(Base, IdMixin):
    __tablename__ = "outsideear_messages"

    conversation_id: Mapped[str] = mapped_column(String(64), index=True)
    author_pid: Mapped[str] = mapped_column(String(40))
    body_enc: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Thanks(Base, IdMixin, TimestampMixin):
    __tablename__ = "outsideear_thanks"

    conversation_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    adviser_id: Mapped[str] = mapped_column(String(64), index=True)
    text_enc: Mapped[str] = mapped_column(Text)
    via_assists: Mapped[bool] = mapped_column(Boolean, default=False)
