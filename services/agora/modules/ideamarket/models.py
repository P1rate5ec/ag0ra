"""Idea Market tables. The full idea text is stored encrypted at rest (agora.core.crypto) and only ever returned
to its owner or to a builder whose Idea Agreement both humans signed."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Idea(IdMixin, TimestampMixin, Base):
    __tablename__ = "ideamarket_ideas"

    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    teaser: Mapped[str] = mapped_column(Text)
    full_text_enc: Mapped[str] = mapped_column(Text)  # Fernet token, never logged, never in events
    fields: Mapped[list] = mapped_column(JSONType, default=list)
    terms: Mapped[dict] = mapped_column(JSONType, default=dict)
    sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str] = mapped_column(String(96))
    status: Mapped[str] = mapped_column(String(16), default="sealed", index=True)  # sealed | matched | withdrawn
    prior_art: Mapped[dict | None] = mapped_column(JSONType, nullable=True)  # {novelty, similar, checked_at}


class IdeaScore(IdMixin, TimestampMixin, Base):
    __tablename__ = "ideamarket_scores"
    __table_args__ = (UniqueConstraint("idea_id", "expert_id", name="uq_ideamarket_score"),)

    idea_id: Mapped[str] = mapped_column(String(64), index=True)
    expert_id: Mapped[str] = mapped_column(String(64), index=True)
    novelty: Mapped[int] = mapped_column(Integer)
    specificity: Mapped[int] = mapped_column(Integer)
    feasibility: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")


class IdeaMatch(IdMixin, TimestampMixin, Base):
    __tablename__ = "ideamarket_matches"

    idea_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    builder_id: Mapped[str] = mapped_column(String(64), index=True)
    pitch: Mapped[str] = mapped_column(Text, default="")
    # proposed -> accepted -> signed ; proposed/accepted -> declined
    status: Mapped[str] = mapped_column(String(16), default="proposed", index=True)
    terms: Mapped[dict] = mapped_column(JSONType, default=dict)  # snapshot of the idea's terms at proposal
    agreement_sha256: Mapped[str] = mapped_column(String(64), default="")  # hash of the exact text both sign
    overlap_check: Mapped[str] = mapped_column(String(16), default="skipped")  # done | skipped | failed
    overlap: Mapped[dict | None] = mapped_column(JSONType, nullable=True)  # referee answers only, no secrets
    owner_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    builder_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class IdeaReveal(IdMixin, TimestampMixin, Base):
    """Audit log: every time a builder (not the owner) is shown the full idea text."""

    __tablename__ = "ideamarket_reveals"

    idea_id: Mapped[str] = mapped_column(String(64), index=True)
    match_id: Mapped[str] = mapped_column(String(64), index=True)
    viewer_id: Mapped[str] = mapped_column(String(64), index=True)
