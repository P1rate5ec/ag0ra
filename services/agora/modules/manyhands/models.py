"""Tables for Many Hands: studies, protocol versions, labs, invites and sealed submissions."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class MHStudy(Base, IdMixin, TimestampMixin):
    __tablename__ = "manyhands_studies"
    proposer_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str | None] = mapped_column(String(64))  # proposer's own group (for ledger credit)
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text, default="")
    protocol: Mapped[str] = mapped_column(Text, default="")
    materials: Mapped[list] = mapped_column(JSONType, default=list)
    required_methods: Mapped[list] = mapped_column(JSONType, default=list)
    data_schema: Mapped[dict] = mapped_column(JSONType, default=dict)
    target_labs: Mapped[int] = mapped_column(Integer, default=20)
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    authorship_rule: Mapped[str] = mapped_column(String(32), default="alphabetical_by_lab")
    authorship_terms: Mapped[str] = mapped_column(Text, default="")
    terms_hash: Mapped[str | None] = mapped_column(String(64))
    protocol_version: Mapped[int] = mapped_column(Integer, default=1)
    protocol_hash: Mapped[str | None] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64))
    # draft | recruiting | closed | released | cancelled
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    pooled: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    manuscript_id: Mapped[str | None] = mapped_column(String(64))


class MHProtocolVersion(Base, IdMixin):
    __tablename__ = "manyhands_protocol_versions"
    __table_args__ = (UniqueConstraint("study_id", "version"),)
    study_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSONType, default=dict)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MHInvite(Base, IdMixin):
    __tablename__ = "manyhands_invites"
    __table_args__ = (UniqueConstraint("study_id", "user_id"),)
    study_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    score: Mapped[float] = mapped_column(default=0.0)
    why: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(16), default="invited")  # invited | declined | joined
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MHLab(Base, IdMixin):
    """A participating lab (a group) that signed the terms."""

    __tablename__ = "manyhands_labs"
    __table_args__ = (UniqueConstraint("study_id", "group_id"),)
    study_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    rep_user_id: Mapped[str] = mapped_column(String(64), index=True)
    lab_name: Mapped[str] = mapped_column(String(200), default="")
    signed_terms_hash: Mapped[str] = mapped_column(String(64))
    signed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    signed_name: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(16), default="accepted")  # accepted | submitted | dropped
    dropped_reason: Mapped[str] = mapped_column(String(500), default="")


class MHSubmission(Base, IdMixin):
    __tablename__ = "manyhands_submissions"
    study_id: Mapped[str] = mapped_column(String(64), index=True)
    lab_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    rows: Mapped[list] = mapped_column(JSONType, default=list)
    protocol_version: Mapped[int] = mapped_column(Integer, default=1)
    deviations: Mapped[list] = mapped_column(JSONType, default=list)
    sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64))
    late: Mapped[bool] = mapped_column(Boolean, default=False)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
