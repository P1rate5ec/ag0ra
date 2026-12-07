"""Forgetful Referee tables. Each secret is AES-256-GCM ciphertext under its own random data key (DEK); the DEK is
stored only wrapped by a per-session key that lives in the KeyService (agora.core.crypto), never in this database.
Erasure clears the columns AND destroys the per-session key, so backed-up copies of these rows are unreadable.
What survives is hashes, seals, answers and an erasure record. `session_key` is legacy (pre-key-service rows)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class RefereeSession(Base, IdMixin, TimestampMixin):
    __tablename__ = "referee_sessions"

    a_kind: Mapped[str] = mapped_column(String(8))  # user | group
    a_id: Mapped[str] = mapped_column(String(64), index=True)
    b_kind: Mapped[str] = mapped_column(String(8))
    b_id: Mapped[str] = mapped_column(String(64), index=True)
    proposed_by: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(Text, default="")
    origin: Mapped[str] = mapped_column(String(32), default="direct")  # direct | escrow | <module>
    origin_ref: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # proposed -> approved -> done ; proposed|approved -> cancelled
    status: Mapped[str] = mapped_column(String(16), default="proposed", index=True)
    questions: Mapped[list] = mapped_column(JSONType, default=list)  # [{"id": "q1", "text": ...}]
    version: Mapped[int] = mapped_column(default=1)
    approvals: Mapped[dict] = mapped_column(JSONType, default=dict)  # {"a": user_id, "b": user_id} for `version`
    session_key: Mapped[str | None] = mapped_column(String(64), nullable=True)  # LEGACY in-DB key; new rows: NULL
    key_ref: Mapped[str | None] = mapped_column(String(96), nullable=True)  # key id in the KeyService (not a key)
    key_destroyed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answers: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    output_valid: Mapped[bool | None] = mapped_column(nullable=True)
    runner: Mapped[str | None] = mapped_column(String(32), nullable=True)
    attested: Mapped[bool] = mapped_column(default=False)
    ran_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    erasure_seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class RefereeSecret(Base, IdMixin, TimestampMixin):
    __tablename__ = "referee_secrets"

    session_id: Mapped[str] = mapped_column(String(64), index=True)
    side: Mapped[str] = mapped_column(String(1))  # a | b
    submitted_by: Mapped[str] = mapped_column(String(64))
    sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ciphertext: Mapped[str | None] = mapped_column(Text, nullable=True)  # base64, NULL after erasure
    nonce: Mapped[str | None] = mapped_column(String(32), nullable=True)
    wrapped_dek: Mapped[str | None] = mapped_column(Text, nullable=True)  # DEK wrapped by the KeyService; NULL after erasure


class RefereeAudit(Base, IdMixin, TimestampMixin):
    __tablename__ = "referee_audit"

    session_id: Mapped[str] = mapped_column(String(64), index=True)
    actor_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
