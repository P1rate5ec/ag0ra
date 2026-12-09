"""Matching tables: fingerprints, outcomes, learned weights, Collision of the Week."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.config import get_settings
from agora.core.db import Base, EmbeddingType, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class Fingerprint(Base, IdMixin, TimestampMixin):
    """One research fingerprint per person: an embedding plus the structured labels used for rules and "why"."""

    __tablename__ = "matching_fingerprints"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    vector: Mapped[list[float] | None] = mapped_column(EmbeddingType(get_settings().embedding_dim), nullable=True)
    # Public-only vector (fields a signed-out stranger may see) for free-text people search (audit N4).
    public_vector: Mapped[list[float] | None] = mapped_column(EmbeddingType(get_settings().embedding_dim), nullable=True)
    index_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    fields: Mapped[list] = mapped_column(JSONType, default=list)  # normalised field labels
    methods: Mapped[list] = mapped_column(JSONType, default=list)
    topics: Mapped[list] = mapped_column(JSONType, default=list)  # topic names (profile + OpenAlex)
    keywords: Mapped[list] = mapped_column(JSONType, default=list)
    coauthors: Mapped[list] = mapped_column(JSONType, default=list)  # coauthor keys from integrations
    needs: Mapped[list] = mapped_column(JSONType, default=list)  # tokens from open questions (for complementary skills)
    goals: Mapped[list] = mapped_column(JSONType, default=list)
    languages: Mapped[list] = mapped_column(JSONType, default=list)
    career_stage: Mapped[str] = mapped_column(String(64), default="")
    n_works: Mapped[int] = mapped_column(Integer, default=0)


class Outcome(Base, IdMixin):
    """Every observed outcome of a suggestion. `features` is the ranking feature snapshot used by the learner."""

    __tablename__ = "matching_outcomes"

    user_id: Mapped[str] = mapped_column(String(64), index=True)  # the person acting / rating
    other_id: Mapped[str] = mapped_column(String(64), index=True)
    # save | skip | unsave | request_sent | request_accepted | fit_good | fit_bad
    kind: Mapped[str] = mapped_column(String(32), index=True)
    features: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Saved(Base, IdMixin):
    """Current saved state (outcomes are the append-only history)."""

    __tablename__ = "matching_saved"
    __table_args__ = (UniqueConstraint("user_id", "other_id", name="uq_matching_saved_pair"),)

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    other_id: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Weights(Base, IdMixin, TimestampMixin):
    """Ranking weights tuned by the learner. One row, key "global"."""

    __tablename__ = "matching_weights"

    key: Mapped[str] = mapped_column(String(32), unique=True, default="global")
    weights: Mapped[dict] = mapped_column(JSONType, default=dict)
    n_outcomes: Mapped[int] = mapped_column(Integer, default=0)


class CollisionOptIn(Base, IdMixin, TimestampMixin):
    __tablename__ = "matching_collision_optins"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    opted_in: Mapped[bool] = mapped_column(Boolean, default=True)


class Collision(Base, IdMixin):
    """A weekly cross-field intro. `pair_key` (sorted ids) is unique so a pair never repeats."""

    __tablename__ = "matching_collisions"

    pair_key: Mapped[str] = mapped_column(String(140), unique=True, index=True)
    user_a: Mapped[str] = mapped_column(String(64), index=True)
    user_b: Mapped[str] = mapped_column(String(64), index=True)
    week: Mapped[str] = mapped_column(String(16), index=True)  # ISO week, e.g. 2026-W49
    bridge: Mapped[str] = mapped_column(String(500), default="")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
