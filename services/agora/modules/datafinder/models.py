"""Tables for "Who Has This Data?". Catalogue entries hold descriptors only, never data."""
from __future__ import annotations

from sqlalchemy import Boolean, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, EmbeddingType, IdMixin, JSONType, TimestampMixin


class DataCard(Base, IdMixin, TimestampMixin):
    __tablename__ = "datafinder_cards"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    modality: Mapped[str] = mapped_column(String(100))  # e.g. "RNA-seq", "MRI", "survey"
    organism: Mapped[str] = mapped_column(String(100), default="")  # organism or material
    size_bucket: Mapped[str] = mapped_column(String(16))  # small | medium | large | very_large
    conditions: Mapped[list] = mapped_column(JSONType, default=list)
    access_terms: Mapped[str] = mapped_column(String(32))  # open | on_request | collaboration | paid | restricted
    rights_status: Mapped[str] = mapped_column(String(32), default="unclear")  # group | institution | unclear
    vector: Mapped[list | None] = mapped_column(EmbeddingType(), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class DataSearch(Base, IdMixin, TimestampMixin):
    __tablename__ = "datafinder_searches"

    searcher_id: Mapped[str] = mapped_column(String(64), index=True)
    query: Mapped[str] = mapped_column(Text)


class DataHit(Base, IdMixin):
    """An opaque per-search handle on a card, so card ids (which could link a group's datasets) are never exposed."""

    __tablename__ = "datafinder_hits"

    search_id: Mapped[str] = mapped_column(String(64), index=True)
    searcher_id: Mapped[str] = mapped_column(String(64), index=True)
    card_id: Mapped[str] = mapped_column(String(64))


class DataRequest(Base, IdMixin, TimestampMixin):
    """A Doorman request to the group behind a hit. The group's human decides whether to reveal itself."""

    __tablename__ = "datafinder_requests"

    hit_id: Mapped[str] = mapped_column(String(64), unique=True)
    searcher_id: Mapped[str] = mapped_column(String(64), index=True)
    card_id: Mapped[str] = mapped_column(String(64))
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | revealed | declined
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    conversation_group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    deal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
