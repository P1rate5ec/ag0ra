"""Assists: signed, sealed thank-yous. No score, no leaderboard."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Assist(Base, IdMixin, TimestampMixin):
    __tablename__ = "assists_assists"
    giver_id: Mapped[str] = mapped_column(String(64), index=True)
    receiver_id: Mapped[str] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(Text)
    help_kind: Mapped[str] = mapped_column(String(32), default="general")
    context_kind: Mapped[str | None] = mapped_column(String(32))
    context_id: Mapped[str | None] = mapped_column(String(200))
    link: Mapped[str | None] = mapped_column(String(500))
    giver_fields: Mapped[list] = mapped_column(JSONType, default=list)
    same_group: Mapped[bool] = mapped_column(Boolean, default=False)
    reciprocal: Mapped[bool] = mapped_column(Boolean, default=False)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)  # pending|accepted|declined
    visible: Mapped[bool] = mapped_column(Boolean, default=False)
    canonical: Mapped[str] = mapped_column(Text, default="")
    sha256: Mapped[str] = mapped_column(String(64), default="")
    seal_id: Mapped[str | None] = mapped_column(String(64))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
