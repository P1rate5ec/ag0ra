"""Cold Read: confidential 60-second reads by strangers."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class CRVolunteer(Base, IdMixin, TimestampMixin):
    __tablename__ = "coldread_volunteers"
    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class CRSubmission(Base, IdMixin, TimestampMixin):
    __tablename__ = "coldread_submissions"
    author_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(300), default="")
    abstract: Mapped[str] = mapped_column(Text)
    abstract_hash: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(16), default="anyone")  # anyone | outside_field | field
    target_field: Mapped[str] = mapped_column(String(200), default="")
    readers_wanted: Mapped[int] = mapped_column(Integer, default=2)
    status: Mapped[str] = mapped_column(String(8), default="open")  # open | closed
    comparison: Mapped[str | None] = mapped_column(Text)
    comparison_by: Mapped[str | None] = mapped_column(String(16))  # llm | heuristic


class CRAssignment(Base, IdMixin, TimestampMixin):
    __tablename__ = "coldread_assignments"
    submission_id: Mapped[str] = mapped_column(String(64), index=True)
    reader_id: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(10), default="invited", index=True)  # invited|opened|answered|expired|declined
    ack_confidentiality: Mapped[bool] = mapped_column(Boolean, default=False)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    helpful: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    assist_id: Mapped[str | None] = mapped_column(String(64))


class CRReading(Base, IdMixin, TimestampMixin):
    __tablename__ = "coldread_readings"
    submission_id: Mapped[str] = mapped_column(String(64), index=True)
    assignment_id: Mapped[str | None] = mapped_column(String(64), index=True)  # None for AI readers
    ai: Mapped[bool] = mapped_column(Boolean, default=False)
    label: Mapped[str] = mapped_column(String(32), default="")
    understood: Mapped[dict] = mapped_column(JSONType, default=dict)
