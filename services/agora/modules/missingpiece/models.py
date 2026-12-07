"""Tables for Missing Piece requests, Opportunity team-builder and Replicate This."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class MPRequest(Base, IdMixin, TimestampMixin):
    __tablename__ = "missingpiece_requests"
    author_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str | None] = mapped_column(String(64), index=True)  # posted on behalf of a group
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    skills: Mapped[list] = mapped_column(JSONType, default=list)
    field: Mapped[str] = mapped_column(String(200), default="")
    offers: Mapped[list] = mapped_column(JSONType, default=list)  # coauthorship|paid|acknowledgement|skill_swap
    visibility: Mapped[str] = mapped_column(String(16), default="targeted")  # targeted | board
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open|resolved|closed
    batch_size: Mapped[int] = mapped_column(Integer, default=5)
    waves: Mapped[int] = mapped_column(Integer, default=0)
    last_pinged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    helper_id: Mapped[str | None] = mapped_column(String(64))
    resolution_note: Mapped[str] = mapped_column(Text, default="")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MPPing(Base, IdMixin):
    __tablename__ = "missingpiece_pings"
    request_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    referred_by: Mapped[str | None] = mapped_column(String(64))
    why: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(16), default="pinged")  # pinged|helping|declined
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MPSettings(Base, IdMixin):
    __tablename__ = "missingpiece_settings"
    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    pings_enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class Opportunity(Base, IdMixin, TimestampMixin):
    __tablename__ = "missingpiece_opportunities"
    poster_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # grant | conference | postdoc | job
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    fields: Mapped[list] = mapped_column(JSONType, default=list)
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    url: Mapped[str] = mapped_column(String(1000), default="")
    status: Mapped[str] = mapped_column(String(16), default="open")


class TeamInvite(Base, IdMixin):
    __tablename__ = "missingpiece_team_invites"
    opportunity_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    inviter_id: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="invited")  # invited|accepted|declined
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReplicationChallenge(Base, IdMixin, TimestampMixin):
    __tablename__ = "missingpiece_replication_challenges"
    subject_kind: Mapped[str] = mapped_column(String(32), index=True)  # post | paper | registry
    subject_id: Mapped[str] = mapped_column(String(128), index=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    code_url: Mapped[str] = mapped_column(String(1000), default="")
    data_url: Mapped[str] = mapped_column(String(1000), default="")
    required_agreeing: Mapped[int] = mapped_column(Integer, default=2)  # K
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed


class ReplicationResult(Base, IdMixin):
    __tablename__ = "missingpiece_replication_results"
    challenge_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    outcome: Mapped[str] = mapped_column(String(24))  # replicated | partially | not_replicated
    report: Mapped[str] = mapped_column(Text, default="")
    artifact_hashes: Mapped[list] = mapped_column(JSONType, default=list)
    owner_response: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
