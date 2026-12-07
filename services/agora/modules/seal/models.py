"""Seal tables: sealed records, the append-only hash-chain log, and stored timestamp proofs."""
from __future__ import annotations

from sqlalchemy import Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Seal(Base, IdMixin, TimestampMixin):
    __tablename__ = "seal_seals"

    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(64), index=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    meta: Mapped[dict] = mapped_column(JSONType, default=dict)
    # {"type": "all_of"|"k_of_n", "approvers": [...], "k": int, "not_before": iso|None} or None
    release_policy: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    approvals: Mapped[list] = mapped_column(JSONType, default=list)  # [{"user_id", "at"}]
    released_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Server-side envelope encryption (NOT end-to-end): AES-256-GCM, per-seal key wrapped by the server key.
    ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    nonce: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    wrapped_key: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    key_nonce: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    key_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stamped_at: Mapped[str] = mapped_column(String(40))  # ISO time committed in the chain entry


class ChainEntry(Base):
    """Append-only log. entry_hash = sha256("agora-seal-chain/v1|seq|prev_hash|sha256|seal_id|at")."""

    __tablename__ = "seal_chain"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    seal_id: Mapped[str] = mapped_column(String(64), index=True)
    sha256: Mapped[str] = mapped_column(String(64))
    prev_hash: Mapped[str] = mapped_column(String(64), unique=True)
    at: Mapped[str] = mapped_column(String(40))
    entry_hash: Mapped[str] = mapped_column(String(64), unique=True)


class Proof(Base, IdMixin, TimestampMixin):
    __tablename__ = "seal_proofs"

    seal_id: Mapped[str] = mapped_column(String(64), index=True)
    method: Mapped[str] = mapped_column(String(32))  # local_chain | rfc3161 | opentimestamps
    status: Mapped[str] = mapped_column(String(16), default="complete")  # complete | pending | failed
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")
