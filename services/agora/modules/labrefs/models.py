"""Two-Way References tables. Nothing here is ever returned raw to a counterparty: see service.py views."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Lab(Base, IdMixin, TimestampMixin):
    __tablename__ = "labrefs_labs"

    name: Mapped[str] = mapped_column(String(200))
    institution_domain: Mapped[str] = mapped_column(String(200), default="", index=True)
    pi_orcid: Mapped[str] = mapped_column(String(32), index=True)  # never returned by any route
    created_by: Mapped[str] = mapped_column(String(64), index=True)


class Affiliation(Base, IdMixin, TimestampMixin):
    """A verified lab membership. Stores the evidence TYPE only, never documents."""

    __tablename__ = "labrefs_affiliations"

    lab_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="former")  # former | current
    evidence: Mapped[str] = mapped_column(String(32))  # coauthorship | email_domain | orcid_employment
    open_to_questions: Mapped[bool] = mapped_column(Boolean, default=True)  # current members must opt in


class Inquiry(Base, IdMixin, TimestampMixin):
    __tablename__ = "labrefs_inquiries"

    lab_id: Mapped[str] = mapped_column(String(64), index=True)
    candidate_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Invite(Base, IdMixin, TimestampMixin):
    """A private 'are you willing?' ask in one alum's inbox. The candidate never sees invites."""

    __tablename__ = "labrefs_invites"

    inquiry_id: Mapped[str] = mapped_column(String(64), index=True)
    member_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | accepted | declined
    thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Thread(Base, IdMixin, TimestampMixin):
    """One private Q&A between a candidate and one alum. Participant ids are random per thread."""

    __tablename__ = "labrefs_threads"

    inquiry_id: Mapped[str] = mapped_column(String(64), index=True)
    candidate_id: Mapped[str] = mapped_column(String(64), index=True)
    member_id: Mapped[str] = mapped_column(String(64), index=True)
    candidate_pid: Mapped[str] = mapped_column(String(40))
    member_pid: Mapped[str] = mapped_column(String(40))
    candidate_persona: Mapped[dict] = mapped_column(JSONType, default=dict)  # {pen_name, badges} snapshot
    member_persona: Mapped[dict] = mapped_column(JSONType, default=dict)
    answers: Mapped[dict] = mapped_column(JSONType, default=dict)  # structured answers from the alum
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Message(Base, IdMixin):
    __tablename__ = "labrefs_messages"

    thread_id: Mapped[str] = mapped_column(String(64), index=True)
    author_pid: Mapped[str] = mapped_column(String(40))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
