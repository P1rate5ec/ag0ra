"""Feed tables: indexed statuses (with embeddings), post discussions, the Dead Ends board, and a member's For you
preferences and feedback."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text, UniqueConstraint, false, true
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, EmbeddingType, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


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


class FeedPreference(Base, IdMixin, TimestampMixin):
    """A member's Home feed choices. No row = the defaults below."""

    __tablename__ = "feed_preferences"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    home_default: Mapped[str] = mapped_column(String(16), default="following", server_default="following")  # following | for_you
    # Rank For you with the member's own research profile.
    personalize: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # Also learn from the member's own likes and saves (opt-in).
    learn_from_activity: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # Let For you suggest this member's public posts to people who do not follow them.
    recommendable: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())


class FeedSignal(Base, IdMixin):
    """What a member told For you about one post: `less` / `more` (their explicit feedback) or `liked` / `saved`
    (kept only while they opted in to learning from activity). Private to the member; never shown to the author."""

    __tablename__ = "feed_signals"
    __table_args__ = (UniqueConstraint("user_id", "status_id", "kind", name="uq_feed_signals_user_status_kind"),)

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    status_id: Mapped[str] = mapped_column(String(64), index=True)
    author_user_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    kind: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
