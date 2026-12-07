from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class PassportTest(Base, IdMixin):
    """A test result recorded against an agent (House Exam, Signed Skills, ...)."""

    __tablename__ = "passport_tests"

    agent_id: Mapped[str] = mapped_column(String(64), index=True)
    test_kind: Mapped[str] = mapped_column(String(48))
    name: Mapped[str] = mapped_column(String(200))
    result: Mapped[str] = mapped_column(String(64))  # "pass" | "fail" | a score such as "0.82"
    evidence_ref: Mapped[str] = mapped_column(String(300), default="")
    agent_version: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class PassportPrefs(Base, IdMixin, TimestampMixin):
    __tablename__ = "passport_prefs"

    agent_id: Mapped[str] = mapped_column(String(64), unique=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_display: Mapped[str] = mapped_column(String(16), default="name")  # name | pen_name


class StandingTerms(Base, IdMixin, TimestampMixin):
    __tablename__ = "passport_terms"
    __table_args__ = (UniqueConstraint("subject_kind", "subject_id"),)

    subject_kind: Mapped[str] = mapped_column(String(8))  # user | group
    subject_id: Mapped[str] = mapped_column(String(64), index=True)
    offers: Mapped[list] = mapped_column(JSONType, default=list)
    published_by: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class Allowance(Base, IdMixin, TimestampMixin):
    __tablename__ = "passport_allowances"

    agent_id: Mapped[str] = mapped_column(String(64), unique=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    currency: Mapped[str] = mapped_column(String(8), default="CAD")
    per_tx_minor: Mapped[int] = mapped_column(Integer, default=0)
    per_day_minor: Mapped[int] = mapped_column(Integer, default=0)
    per_month_minor: Mapped[int] = mapped_column(Integer, default=0)
    purposes: Mapped[list] = mapped_column(JSONType, default=list)  # empty = nothing allowed
    counterparties: Mapped[list | None] = mapped_column(JSONType, nullable=True)  # None = any counterparty
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class SpendRecord(Base, IdMixin):
    """A reservation made by authorize_spend. Counted against day/month windows until released."""

    __tablename__ = "passport_spends"

    agent_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    amount_minor: Mapped[int] = mapped_column(Integer)
    purpose: Mapped[str] = mapped_column(String(64))
    counterparty_id: Mapped[str] = mapped_column(String(64), default="")
    approval_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    released: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
