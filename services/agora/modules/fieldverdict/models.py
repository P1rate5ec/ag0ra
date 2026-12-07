from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class FVModel(IdMixin, TimestampMixin, Base):
    __tablename__ = "fieldverdict_models"
    label: Mapped[str] = mapped_column(String(120))
    vendor: Mapped[str] = mapped_column(String(120))
    vendor_domains: Mapped[list] = mapped_column(JSONType, default=list)
    provider: Mapped[str] = mapped_column(String(200), default="fake")
    zero_retention: Mapped[bool] = mapped_column(Boolean, default=False)  # provider terms: no training, no retention
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Question(IdMixin, TimestampMixin, Base):
    __tablename__ = "fieldverdict_questions"
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    field: Mapped[str] = mapped_column(String(80), index=True)
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | retired
    retire_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    is_gold: Mapped[bool] = mapped_column(Boolean, default=False)


class Answer(IdMixin, TimestampMixin, Base):
    __tablename__ = "fieldverdict_answers"
    question_id: Mapped[str] = mapped_column(String(64), index=True)
    model_id: Mapped[str] = mapped_column(String(64), index=True)  # "__decoy__" for a gold question's wrong answer
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)


class Matchup(IdMixin, TimestampMixin, Base):
    __tablename__ = "fieldverdict_matchups"
    voter_id: Mapped[str] = mapped_column(String(64), index=True)
    field: Mapped[str] = mapped_column(String(80), index=True)
    question_id: Mapped[str] = mapped_column(String(64))
    left_answer_id: Mapped[str] = mapped_column(String(64))
    right_answer_id: Mapped[str] = mapped_column(String(64))
    left_model_id: Mapped[str] = mapped_column(String(64))
    right_model_id: Mapped[str] = mapped_column(String(64))
    choice: Mapped[str | None] = mapped_column(String(8), nullable=True)  # A | B | tie
    is_gold: Mapped[bool] = mapped_column(Boolean, default=False)
    gold_passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class ConflictDeclaration(IdMixin, TimestampMixin, Base):
    __tablename__ = "fieldverdict_conflicts"
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    vendor: Mapped[str] = mapped_column(String(120))
