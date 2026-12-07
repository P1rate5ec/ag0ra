"""Reputation tables. The credit ledger is append-only: an undo adds a negative reversal row."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, TimestampMixin
from agora.core.ids import utcnow


class ReputationCredit(Base, IdMixin):
    """One Radiant grant (amount > 0) or the reversal of one (amount < 0, `reverses_id` set)."""

    __tablename__ = "reputation_credits"
    __table_args__ = (Index("ix_reputation_credits_user_source", "user_id", "source_key"),)

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    # what earned it: an event type ("assists.accepted"), "award.<kind>" or "manual"
    source_event: Mapped[str] = mapped_column(String(100))
    source_id: Mapped[str] = mapped_column(String(200), default="")
    # idempotency key: source_event + source_id (+ earner); one live credit per (user_id, source_key)
    source_key: Mapped[str] = mapped_column(String(320))
    from_user_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # amount before caps (so a moderator can see what the caps dropped)
    requested: Mapped[int] = mapped_column(Integer, default=0)
    reverses_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ReputationAward(Base, IdMixin):
    __tablename__ = "reputation_awards"

    kind: Mapped[str] = mapped_column(String(32), index=True)  # prime_radiant | vault | seldon_crisis | whisper_ship | peer
    giver_id: Mapped[str] = mapped_column(String(64), index=True)
    receiver_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    target_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    note: Mapped[str] = mapped_column(String(500), default="")
    visible: Mapped[bool] = mapped_column(Boolean, default=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ReputationSettings(Base, IdMixin, TimestampMixin):
    __tablename__ = "reputation_settings"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    rank_visibility: Mapped[str] = mapped_column(String(16), default="private")  # public | connections | private
    under_review: Mapped[bool] = mapped_column(Boolean, default=False)
    bombadil_nod: Mapped[bool] = mapped_column(Boolean, default=False)
    # highest step already announced, so a reversal and re-earn never repeats a rank-up notification
    highest_step: Mapped[int] = mapped_column(Integer, default=1)


class ReputationGroupSettings(Base, IdMixin, TimestampMixin):
    """Spec 2.7: owners can turn recognition off in sensitive groups (default on)."""

    __tablename__ = "reputation_group_settings"

    group_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    recognition_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
