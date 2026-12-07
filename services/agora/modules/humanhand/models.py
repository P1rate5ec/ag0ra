from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class HHRecord(Base, IdMixin, TimestampMixin):
    """A Human Hand Record for one work item. status: draft | sealed."""

    __tablename__ = "humanhand_records"

    item_id: Mapped[str] = mapped_column(String(64), index=True)  # an ipregistry Title id or any work id
    title: Mapped[str] = mapped_column(String(300))
    group_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    record_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class HHEntry(Base, IdMixin, TimestampMixin):
    """One human contribution. `evidence` holds references only (ids, hashes), never content."""

    __tablename__ = "humanhand_entries"

    record_id: Mapped[str] = mapped_column(String(64), index=True)
    category: Mapped[str] = mapped_column(String(32))
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    happened_at: Mapped[str] = mapped_column(String(32))  # ISO date or datetime
    summary: Mapped[str] = mapped_column(Text, default="")
    evidence: Mapped[list] = mapped_column(JSONType, default=list)
    added_by: Mapped[str] = mapped_column(String(64))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class HHAIUse(Base, IdMixin, TimestampMixin):
    """AI involvement: which agent/model did what. source: declared | agents_audit."""

    __tablename__ = "humanhand_ai_uses"

    record_id: Mapped[str] = mapped_column(String(64), index=True)
    agent_or_model: Mapped[str] = mapped_column(String(200))
    tasks: Mapped[list] = mapped_column(JSONType, default=list)
    source: Mapped[str] = mapped_column(String(16), default="declared")
    detail: Mapped[dict] = mapped_column(JSONType, default=dict)  # counts / first/last timestamps only
    added_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
