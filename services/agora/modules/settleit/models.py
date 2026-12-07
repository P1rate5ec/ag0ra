"""Tables for Settle It: disputes, claims, test versions, signatures, result, responses."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class SIDispute(Base, IdMixin, TimestampMixin):
    __tablename__ = "settleit_disputes"
    topic: Mapped[str] = mapped_column(String(300))
    party_a_id: Mapped[str] = mapped_column(String(64), index=True)
    party_b_id: Mapped[str] = mapped_column(String(64), index=True)
    source_kind: Mapped[str] = mapped_column(String(16), default="none")  # feed_thread | group | none
    source_ref: Mapped[str] = mapped_column(String(200), default="")
    # invited | negotiating | sealed | lab_pending | running | resulted | declined | cancelled
    status: Mapped[str] = mapped_column(String(16), default="invited", index=True)
    current_version: Mapped[int] = mapped_column(Integer, default=0)
    sealed_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    seal_id: Mapped[str | None] = mapped_column(String(64))
    seal_sha256: Mapped[str | None] = mapped_column(String(64))
    lab_user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    lab_proposed_by: Mapped[str | None] = mapped_column(String(64))
    lab_approved_by: Mapped[list] = mapped_column(JSONType, default=list)
    lab_accepted: Mapped[bool] = mapped_column(Boolean, default=False)
    escrow_deal_id: Mapped[str | None] = mapped_column(String(64))
    escrow_note: Mapped[str] = mapped_column(String(300), default="")
    publish_consent: Mapped[list] = mapped_column(JSONType, default=list)  # party ids who agreed to a public page


class SIClaim(Base, IdMixin, TimestampMixin):
    __tablename__ = "settleit_claims"
    __table_args__ = (UniqueConstraint("dispute_id", "user_id"),)
    dispute_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    claim: Mapped[str] = mapped_column(Text, default="")
    would_change_mind: Mapped[str] = mapped_column(Text, default="")
    prediction: Mapped[str] = mapped_column(Text, default="")


class SITest(Base, IdMixin):
    __tablename__ = "settleit_tests"
    __table_args__ = (UniqueConstraint("dispute_id", "version"),)
    dispute_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    proposed_by: Mapped[str] = mapped_column(String(64))
    protocol: Mapped[str] = mapped_column(Text)
    success_criteria: Mapped[dict] = mapped_column(JSONType, default=dict)  # outcome key -> description
    inconclusive_criteria: Mapped[str] = mapped_column(Text, default="")
    signed_by: Mapped[list] = mapped_column(JSONType, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SIResult(Base, IdMixin):
    __tablename__ = "settleit_results"
    dispute_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    lab_user_id: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(64))
    observations: Mapped[str] = mapped_column(Text, default="")
    data_sha256: Mapped[str | None] = mapped_column(String(64))
    sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64))
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SIResponse(Base, IdMixin):
    __tablename__ = "settleit_responses"
    __table_args__ = (UniqueConstraint("dispute_id", "user_id"),)
    dispute_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
