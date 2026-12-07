"""Tables for the Front Desk: one AI desk per paper, the author's notes, and the question queue."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, EmbeddingType, IdMixin, JSONType, TimestampMixin


class Desk(Base, IdMixin, TimestampMixin):
    __tablename__ = "frontdesk_desks"
    paper_key: Mapped[str] = mapped_column(String(300), unique=True)  # "doi:10.x/y" or "arxiv:2101.00001"
    slug: Mapped[str] = mapped_column(String(300), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(600))
    abstract: Mapped[str] = mapped_column(Text, default="")
    authors: Mapped[list] = mapped_column(JSONType, default=list)
    year: Mapped[int | None] = mapped_column(Integer)
    doi: Mapped[str | None] = mapped_column(String(300))
    arxiv_id: Mapped[str | None] = mapped_column(String(64))
    url: Mapped[str | None] = mapped_column(String(600))
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    # active | pending_verification | taken_down
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    verification_method: Mapped[str] = mapped_column(String(16), default="")  # works | orcid | moderator | ""
    away: Mapped[bool] = mapped_column(Boolean, default=False)
    away_message: Mapped[str] = mapped_column(String(500), default="")
    digest: Mapped[str] = mapped_column(String(16), default="instant")  # instant | daily
    abstract_embedding: Mapped[list | None] = mapped_column(EmbeddingType(), nullable=True)
    report_count: Mapped[int] = mapped_column(Integer, default=0)
    takedown_reason: Mapped[str] = mapped_column(String(500), default="")
    last_digest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DeskStaff(Base, IdMixin):
    __tablename__ = "frontdesk_staff"
    __table_args__ = (UniqueConstraint("desk_id", "user_id"),)
    desk_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)


class DeskNote(Base, IdMixin, TimestampMixin):
    __tablename__ = "frontdesk_notes"
    desk_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(24), default="other")
    quotable: Mapped[bool] = mapped_column(Boolean, default=False)  # False = private: informs answers, never quoted
    embedding: Mapped[list | None] = mapped_column(EmbeddingType(), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    source_question_id: Mapped[str | None] = mapped_column(String(64))


class DeskQuestion(Base, IdMixin, TimestampMixin):
    __tablename__ = "frontdesk_questions"
    desk_id: Mapped[str] = mapped_column(String(64), index=True)
    asker_id: Mapped[str | None] = mapped_column(String(64), index=True)
    ip_hash: Mapped[str] = mapped_column(String(64), default="")
    token_hash: Mapped[str] = mapped_column(String(64), default="")  # anonymous askers poll with a token
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list | None] = mapped_column(EmbeddingType(), nullable=True)
    # answered (by the desk) | escalated (waiting for the author) | resolved (author answered) | dismissed | hidden
    status: Mapped[str] = mapped_column(String(16), default="escalated", index=True)
    answered_by: Mapped[str] = mapped_column(String(8), default="")  # desk | author
    answer: Mapped[str] = mapped_column(Text, default="")
    draft_answer: Mapped[str] = mapped_column(Text, default="")  # the desk's unsure draft, shown to the author only
    confidence: Mapped[str] = mapped_column(String(8), default="none")
    citations: Mapped[list] = mapped_column(JSONType, default=list)
    escalation_reason: Mapped[str] = mapped_column(String(32), default="")
    ask_count: Mapped[int] = mapped_column(Integer, default=1)
    published: Mapped[bool] = mapped_column(Boolean, default=False)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answered_by_user: Mapped[str | None] = mapped_column(String(64))
    report_count: Mapped[int] = mapped_column(Integer, default=0)
