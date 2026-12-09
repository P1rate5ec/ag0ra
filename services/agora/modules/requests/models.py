from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


def pair_key(a: str, b: str) -> str:
    """The unordered pair as one string (sorted ids), so A->B and B->A share a key."""
    x, y = (a, b) if a < b else (b, a)
    return f"{x}:{y}"


class ConnectRequest(Base, IdMixin, TimestampMixin):
    __tablename__ = "requests_requests"
    # At most one pending request per pair, in either direction (parallel sends cannot both insert).
    __table_args__ = (Index("uq_requests_pending_pair", "pair_key", unique=True,
                            postgresql_where=text("status = 'pending'"), sqlite_where=text("status = 'pending'")),)

    from_user_id: Mapped[str] = mapped_column(String(64), index=True)
    to_user_id: Mapped[str] = mapped_column(String(64), index=True)
    note: Mapped[str] = mapped_column(String(600), default="")
    proposed_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # pending | accepted | declined | withdrawn
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decline_note: Mapped[str] = mapped_column(String(300), default="")
    decline_note_shared: Mapped[bool] = mapped_column(Boolean, default=False)
    # inbox | filtered (contact preferences or a restrict; the sender is never told)
    folder: Mapped[str] = mapped_column(String(16), default="inbox", server_default="inbox", index=True)
    pair_key: Mapped[str] = mapped_column(String(130), default="", server_default="")  # pair_key(from, to)


class Connection(Base, IdMixin, TimestampMixin):
    """user_a < user_b (sorted) so a pair has exactly one row."""

    __tablename__ = "requests_connections"
    __table_args__ = (UniqueConstraint("user_a", "user_b"),)

    user_a: Mapped[str] = mapped_column(String(64), index=True)
    user_b: Mapped[str] = mapped_column(String(64), index=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Interview(Base, IdMixin, TimestampMixin):
    __tablename__ = "requests_interviews"

    kind: Mapped[str] = mapped_column(String(8), default="pair")  # pair | group
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    jitsi_url: Mapped[str] = mapped_column(String(300), default="")
    participant_ids: Mapped[list] = mapped_column(JSONType, default=list)
    # group interviews
    group_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)  # the real group
    interview_group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # private interview channel
    newcomer_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    decision: Mapped[str | None] = mapped_column(String(16), nullable=True)  # admitted | declined
    rate_due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reminded: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed


class InterviewParticipant(Base, IdMixin):
    """Who takes part in an interview, one row per person, so "my interviews" is an indexed lookup
    (`Interview.participant_ids` stays as the ordered list the rest of the code reads)."""

    __tablename__ = "requests_interview_participants"
    __table_args__ = (UniqueConstraint("interview_id", "user_id", name="uq_requests_interview_participant"),)

    interview_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)


class FitRating(Base, IdMixin, TimestampMixin):
    """Private. Never returned to anyone but the rater."""

    __tablename__ = "requests_ratings"
    __table_args__ = (UniqueConstraint("interview_id", "rater_id"),)

    interview_id: Mapped[str] = mapped_column(String(64), index=True)
    rater_id: Mapped[str] = mapped_column(String(64), index=True)
    other_id: Mapped[str] = mapped_column(String(64))
    good_fit: Mapped[bool] = mapped_column(Boolean)
    note: Mapped[str] = mapped_column(String(1000), default="")
