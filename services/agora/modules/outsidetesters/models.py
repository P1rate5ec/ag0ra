from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, EmbeddingType, IdMixin, JSONType, TimestampMixin


class Programme(IdMixin, TimestampMixin, Base):
    __tablename__ = "outsidetesters_programmes"
    owner_group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    model_label: Mapped[str] = mapped_column(String(200))
    domain: Mapped[str] = mapped_column(String(40))
    field: Mapped[str] = mapped_column(String(80))
    scope: Mapped[str] = mapped_column(Text)
    rules: Mapped[str] = mapped_column(Text)
    finding_definition: Mapped[str] = mapped_column(Text)
    bounty_table: Mapped[dict] = mapped_column(JSONType, default=dict)  # severity -> amount_minor
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    arbiter_id: Mapped[str] = mapped_column(String(64))
    disclosure_days: Mapped[int] = mapped_column(Integer, default=90)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed


class Enrollment(IdMixin, TimestampMixin, Base):
    __tablename__ = "outsidetesters_enrollments"
    programme_id: Mapped[str] = mapped_column(String(64), index=True)
    tester_id: Mapped[str] = mapped_column(String(64), index=True)
    evidence: Mapped[list] = mapped_column(JSONType, default=list)
    agreed_rules_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | approved | rejected


class RoomSession(IdMixin, TimestampMixin, Base):
    __tablename__ = "outsidetesters_sessions"
    programme_id: Mapped[str] = mapped_column(String(64), index=True)
    tester_id: Mapped[str] = mapped_column(String(64), index=True)
    room_ref: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed


class Finding(IdMixin, TimestampMixin, Base):
    __tablename__ = "outsidetesters_findings"
    programme_id: Mapped[str] = mapped_column(String(64), index=True)
    tester_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    severity_claimed: Mapped[str] = mapped_column(String(16))
    severity_final: Mapped[str | None] = mapped_column(String(16), nullable=True)
    sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embedding: Mapped[list | None] = mapped_column(EmbeddingType(256), nullable=True)
    duplicate_of: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # submitted -> accepted | rejected | duplicate ; disputed -> accepted | rejected (arbiter)
    status: Mapped[str] = mapped_column(String(16), default="submitted")
    dispute_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disclose_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payout_minor: Mapped[int] = mapped_column(Integer, default=0)
    deal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
