"""Rosetta tables: one stored Blind Spot Report per user, plus feedback for tuning."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class RosettaReport(Base, IdMixin, TimestampMixin):
    __tablename__ = "rosetta_reports"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    items: Mapped[list] = mapped_column(JSONType, default=list)
    profile_hash: Mapped[str] = mapped_column(String(64), default="")
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    runs: Mapped[list] = mapped_column(JSONType, default=list)  # ISO times of generations (rate limit)
    llm_used: Mapped[bool] = mapped_column(Boolean, default=False)


class RosettaFeedback(Base, IdMixin, TimestampMixin):
    __tablename__ = "rosetta_feedback"

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    report_id: Mapped[str] = mapped_column(String(64), index=True)
    item_key: Mapped[str] = mapped_column(String(64))
    verdict: Mapped[str] = mapped_column(String(16))  # useful | not_new | wrong
