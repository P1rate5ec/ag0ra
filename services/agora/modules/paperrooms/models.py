from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class PaperRoom(Base, IdMixin, TimestampMixin):
    __tablename__ = "paperrooms_rooms"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    key: Mapped[str] = mapped_column(String(320), index=True)  # "doi:..." or "arxiv:..."
    doi: Mapped[str | None] = mapped_column(String(300), index=True)
    arxiv_id: Mapped[str | None] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(500), default="")
    abstract: Mapped[str] = mapped_column(Text, default="")
    authors: Mapped[list] = mapped_column(JSONType, default=list)
    year: Mapped[int | None] = mapped_column(Integer)
    url: Mapped[str] = mapped_column(String(500), default="")
    references: Mapped[list] = mapped_column(JSONType, default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    questions: Mapped[list] = mapped_column(JSONType, default=list)
    links: Mapped[list] = mapped_column(JSONType, default=list)
    last_regen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JournalClub(Base, IdMixin, TimestampMixin):
    __tablename__ = "paperrooms_clubs"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[str] = mapped_column(String(64))
    cadence: Mapped[str] = mapped_column(String(16), default="weekly")  # weekly | biweekly | monthly
    duration_min: Mapped[int] = mapped_column(Integer, default=60)
    window_days: Mapped[int] = mapped_column(Integer, default=3)  # candidate window length
    wake_start: Mapped[float] = mapped_column(Float, default=8.0)  # local hour, inclusive
    wake_end: Mapped[float] = mapped_column(Float, default=21.0)  # local hour, session must end by
    start_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    burden: Mapped[dict] = mapped_column(JSONType, default=dict)  # user_id -> times left outside waking hours


class ClubSession(Base, IdMixin, TimestampMixin):
    __tablename__ = "paperrooms_sessions"

    club_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    jitsi_url: Mapped[str] = mapped_column(String(300))
    paper_id: Mapped[str | None] = mapped_column(String(64))  # ClubPaper id
    status: Mapped[str] = mapped_column(String(16), default="scheduled")  # scheduled | done
    fit_user_ids: Mapped[list] = mapped_column(JSONType, default=list)
    missed_user_ids: Mapped[list] = mapped_column(JSONType, default=list)
    reminders: Mapped[list] = mapped_column(JSONType, default=list)


class ClubPaper(Base, IdMixin, TimestampMixin):
    __tablename__ = "paperrooms_club_papers"

    club_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    key: Mapped[str] = mapped_column(String(320))
    title: Mapped[str] = mapped_column(String(500), default="")
    url: Mapped[str] = mapped_column(String(500), default="")
    meta: Mapped[dict] = mapped_column(JSONType, default=dict)  # doi, arxiv_id, authors, references
    proposed_by: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued | chosen | done


class ClubVote(Base, IdMixin):
    __tablename__ = "paperrooms_club_votes"
    __table_args__ = (UniqueConstraint("paper_id", "user_id"),)

    paper_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64))
