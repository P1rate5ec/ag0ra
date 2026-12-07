"""Anomaly Drawer tables. Entries are private to the owner (or owning group)."""
from __future__ import annotations

import secrets
from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, EmbeddingType, IdMixin, JSONType, TimestampMixin


class AnomalyEntry(Base, IdMixin, TimestampMixin):
    __tablename__ = "anomaly_entries"

    creator_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    mode: Mapped[str] = mapped_column(String(16), default="server")  # server | hash_only
    # descriptor (null in hash_only mode: the server never sees it)
    system: Mapped[str | None] = mapped_column(String(300), nullable=True)
    method: Mapped[str | None] = mapped_column(String(300), nullable=True)
    conditions: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected: Mapped[str | None] = mapped_column(Text, nullable=True)
    observed: Mapped[str | None] = mapped_column(Text, nullable=True)
    magnitude: Mapped[str | None] = mapped_column(String(200), nullable=True)
    direction: Mapped[str | None] = mapped_column(String(100), nullable=True)
    free_text: Mapped[str | None] = mapped_column(Text, nullable=True)  # never used for matching
    tags: Mapped[list] = mapped_column(JSONType, default=list)
    vector: Mapped[list | None] = mapped_column(EmbeddingType(256), nullable=True)
    sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active | deleted


class AnomalyMatch(Base, IdMixin, TimestampMixin):
    """Internal. The similarity score is deliberately not stored."""

    __tablename__ = "anomaly_matches"

    entry_a: Mapped[str] = mapped_column(String(64), index=True)
    entry_b: Mapped[str] = mapped_column(String(64), index=True)
    user_a: Mapped[str] = mapped_column(String(64), index=True)
    user_b: Mapped[str] = mapped_column(String(64), index=True)
    # opaque per-match handle shown instead of any user id (SEC-005)
    handle: Mapped[str] = mapped_column(String(64), default=lambda: secrets.token_urlsafe(16), unique=True)
    consent_a: Mapped[bool | None] = mapped_column(nullable=True)
    consent_b: Mapped[bool | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | introduced | closed
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
