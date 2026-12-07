"""Feed tables: indexed statuses (with embeddings), post discussions and the Dead Ends board."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, EmbeddingType, IdMixin, JSONType, TimestampMixin


class FeedPost(Base, IdMixin):
    __tablename__ = "feed_posts"

    status_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    account_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    visibility: Mapped[str] = mapped_column(String(16), default="public")
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingType(256), nullable=True)


class FeedDiscussion(Base, IdMixin, TimestampMixin):
    """The "Discuss" group of a post (one per status)."""

    __tablename__ = "feed_discussions"

    status_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64))


class FeedDeadEnd(Base, IdMixin, TimestampMixin):
    __tablename__ = "feed_dead_ends"

    author_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    methods: Mapped[list] = mapped_column(JSONType, default=list)
    visibility: Mapped[str] = mapped_column(String(16), default="private")  # private (connections only) | public
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingType(256), nullable=True)
