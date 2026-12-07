"""Tables for Tickles: tickles, proposals, votes, canon entries, reality-meter ratings."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, TimestampMixin


class Tickle(Base, IdMixin, TimestampMixin):
    __tablename__ = "tickles_tickles"
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    premise: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(16), default="hypothetical")  # hypothetical | worldbuilding | scifi_real
    visibility: Mapped[str] = mapped_column(String(8), default="private", index=True)  # public | private
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open (only state for now)


class TickleProposal(Base, IdMixin, TimestampMixin):
    __tablename__ = "tickles_proposals"
    tickle_id: Mapped[str] = mapped_column(String(64), index=True)
    proposer_id: Mapped[str] = mapped_column(String(64), index=True)
    by_agent: Mapped[bool] = mapped_column(Boolean, default=False)
    text: Mapped[str] = mapped_column(Text)
    parent_canon_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open | accepted | rejected
    close_reason: Mapped[str] = mapped_column(String(24), default="")  # threshold | outvoted | expired
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    canon_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class TickleVote(Base, IdMixin, TimestampMixin):
    __tablename__ = "tickles_votes"
    __table_args__ = (UniqueConstraint("proposal_id", "user_id"),)
    proposal_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    vote: Mapped[str] = mapped_column(String(4))  # yes | no


class TickleCanon(Base, IdMixin, TimestampMixin):
    """One accepted entry of a tickle's canon page. `position` orders the page (1, 2, 3, ...)."""

    __tablename__ = "tickles_canon"
    __table_args__ = (UniqueConstraint("tickle_id", "position"),)
    tickle_id: Mapped[str] = mapped_column(String(64), index=True)
    position: Mapped[int] = mapped_column(Integer)
    proposal_id: Mapped[str] = mapped_column(String(64), index=True)
    author_id: Mapped[str] = mapped_column(String(64), index=True)
    by_agent: Mapped[bool] = mapped_column(Boolean, default=False)
    text: Mapped[str] = mapped_column(Text)
    # Light branching: set when this entry forks an alternative continuation after another canon entry.
    parent_canon_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class TickleReality(Base, IdMixin, TimestampMixin):
    __tablename__ = "tickles_reality"
    __table_args__ = (UniqueConstraint("tickle_id", "user_id"),)
    tickle_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    score: Mapped[int] = mapped_column(Integer)
