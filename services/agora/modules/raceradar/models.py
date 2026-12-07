"""Tables for Race Radar. Agora stores only vectors and keyword hashes, never draft text."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, EmbeddingType, IdMixin, JSONType, TimestampMixin


class RadarFingerprint(Base, IdMixin, TimestampMixin):
    __tablename__ = "raceradar_fingerprints"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(80), default="")  # the group's own private label, e.g. "draft A"
    vector: Mapped[list | None] = mapped_column(EmbeddingType(), nullable=True)
    keyword_hashes: Mapped[list] = mapped_column(JSONType, default=list)
    categories: Mapped[list] = mapped_column(JSONType, default=list)  # public arXiv categories to watch
    blind: Mapped[bool] = mapped_column(Boolean, default=False)  # opted in to double-blind overlap (v2)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class RadarAlert(Base, IdMixin, TimestampMixin):
    """A private alert for one group: a public preprint close to one of its drafts. No score is stored or shown."""

    __tablename__ = "raceradar_alerts"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    fingerprint_id: Mapped[str] = mapped_column(String(64), index=True)
    paper_key: Mapped[str] = mapped_column(String(300), index=True)
    paper: Mapped[dict] = mapped_column(JSONType, default=dict)


class RadarOverlap(Base, IdMixin, TimestampMixin):
    """Double-blind overlap between two groups' fingerprints. Identities revealed only if both consent in time."""

    __tablename__ = "raceradar_overlaps"

    fingerprint_a: Mapped[str] = mapped_column(String(64), index=True)
    fingerprint_b: Mapped[str] = mapped_column(String(64), index=True)
    group_a: Mapped[str] = mapped_column(String(64), index=True)
    group_b: Mapped[str] = mapped_column(String(64), index=True)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consent_a: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    consent_b: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # pending | revealed | declined | expired
    status: Mapped[str] = mapped_column(String(16), default="pending")
    seal_ids: Mapped[list] = mapped_column(JSONType, default=list)


class RadarRun(Base, IdMixin):
    __tablename__ = "raceradar_runs"

    kind: Mapped[str] = mapped_column(String(16))  # preprint | overlap
    ran_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    checked: Mapped[int] = mapped_column(Integer, default=0)
