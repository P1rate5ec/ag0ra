from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class PMPilot(Base, IdMixin, TimestampMixin):
    __tablename__ = "pilotmatch_pilots"
    maker_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(300))
    tool_description: Mapped[str] = mapped_column(Text)
    field: Mapped[str] = mapped_column(String(200), default="")
    method: Mapped[str] = mapped_column(String(200), default="")
    requirements: Mapped[str] = mapped_column(Text, default="")
    time_needed: Mapped[str] = mapped_column(String(200), default="")
    offers: Mapped[dict] = mapped_column(JSONType, default=dict)  # free_access, coauthorship, payment_minor, support
    data_terms: Mapped[dict] = mapped_column(JSONType, default=dict)  # where_data_stays, evaluation
    target_labs: Mapped[int] = mapped_column(Integer, default=5)
    window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)  # draft | open | closed


class PMOptIn(Base, IdMixin, TimestampMixin):
    __tablename__ = "pilotmatch_optins"
    group_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    monthly_cap: Mapped[int] = mapped_column(Integer, default=2)
    set_by: Mapped[str] = mapped_column(String(64))


class PMInvite(Base, IdMixin, TimestampMixin):
    __tablename__ = "pilotmatch_invites"
    __table_args__ = (UniqueConstraint("pilot_id", "group_id"),)
    pilot_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    # invited | accepted | declined | completed
    status: Mapped[str] = mapped_column(String(16), default="invited", index=True)
    accepted_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agreement: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    escrow_deal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class PMCheckin(Base, IdMixin, TimestampMixin):
    __tablename__ = "pilotmatch_checkins"
    invite_id: Mapped[str] = mapped_column(String(64), index=True)
    author_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16))  # on_track | blocked | done
    hours_spent: Mapped[float] = mapped_column(Float, default=0.0)
    note: Mapped[str] = mapped_column(String(2000), default="")


class PMFeedback(Base, IdMixin, TimestampMixin):
    __tablename__ = "pilotmatch_feedback"
    invite_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    author_id: Mapped[str] = mapped_column(String(64), index=True)
    outcome: Mapped[str] = mapped_column(String(16))  # worked | partly | did_not
    time_saved_hours: Mapped[float] = mapped_column(Float, default=0.0)
    blockers: Mapped[str] = mapped_column(String(2000), default="")
    comments: Mapped[str] = mapped_column(String(4000), default="")
    publish_verdict: Mapped[bool] = mapped_column(Boolean, default=False)
    verdict_text: Mapped[str] = mapped_column(String(400), default="")
