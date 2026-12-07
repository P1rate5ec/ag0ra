"""Over My Shoulder tables: helper registry, help requests, dispatch pings, ratings."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Helper(Base, IdMixin, TimestampMixin):
    __tablename__ = "overmyshoulder_helpers"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    skills_text: Mapped[str] = mapped_column(String(2000), default="")
    instruments: Mapped[list] = mapped_column(JSONType, default=list)  # normalised tags
    evidence: Mapped[dict] = mapped_column(JSONType, default=dict)  # {tag: {n, titles}} from imported works
    languages: Mapped[list] = mapped_column(JSONType, default=list)  # ISO 639-1 codes
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    windows: Mapped[list] = mapped_column(JSONType, default=list)  # [{days:[0..6], start:"HH:MM", end:"HH:MM"}] local time
    on_call_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sessions_count: Mapped[int] = mapped_column(Integer, default=0)
    rating_sum: Mapped[int] = mapped_column(Integer, default=0)
    rating_count: Mapped[int] = mapped_column(Integer, default=0)
    no_show_count: Mapped[int] = mapped_column(Integer, default=0)


class HelpRequest(Base, IdMixin, TimestampMixin):
    __tablename__ = "overmyshoulder_requests"

    requester_id: Mapped[str] = mapped_column(String(64), index=True)
    instrument: Mapped[str] = mapped_column(String(200))
    instrument_tags: Mapped[list] = mapped_column(JSONType, default=list)
    problem: Mapped[str] = mapped_column(String(300))
    urgency: Mapped[str] = mapped_column(String(8), default="normal")  # low | normal | high
    languages: Mapped[list] = mapped_column(JSONType, default=list)
    # dispatching | matched | completed | unanswered | cancelled
    state: Mapped[str] = mapped_column(String(16), default="dispatching", index=True)
    wave: Mapped[int] = mapped_column(Integer, default=0)
    next_wave_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    helper_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    room_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recording_consent: Mapped[dict] = mapped_column(JSONType, default=dict)  # {user_id: bool}
    fallback: Mapped[dict] = mapped_column(JSONType, default=dict)  # {"secondopinion": escalation_id}


class Ping(Base, IdMixin, TimestampMixin):
    __tablename__ = "overmyshoulder_pings"

    request_id: Mapped[str] = mapped_column(String(64), index=True)
    helper_id: Mapped[str] = mapped_column(String(64), index=True)
    wave: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="pinged")  # pinged | accepted | declined | closed | no_show


class Rating(Base, IdMixin, TimestampMixin):
    __tablename__ = "overmyshoulder_ratings"

    request_id: Mapped[str] = mapped_column(String(64), index=True)
    rater_id: Mapped[str] = mapped_column(String(64), index=True)
    ratee_id: Mapped[str] = mapped_column(String(64), index=True)
    stars: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(String(1000), default="")
