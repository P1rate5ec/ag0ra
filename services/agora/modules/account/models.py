from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, false, true
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, TimestampMixin


class AccountProvisioning(Base, IdMixin, TimestampMixin):
    """One row per user: did the Zulip and Mastodon accounts get created, and why not if not."""

    __tablename__ = "account_provisioning"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    zulip_status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | ok | failed | skipped
    mastodon_status: Mapped[str] = mapped_column(String(16), default="pending")  # also not_linked (feed link not done)
    zulip_error: Mapped[str] = mapped_column(Text, default="")  # short message only, never secrets
    mastodon_error: Mapped[str] = mapped_column(Text, default="")
    deprovision_error: Mapped[str] = mapped_column(Text, default="")  # last failure of a ban/delete/unban call
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AccountFeedLink(Base, IdMixin, TimestampMixin):
    """A pending feed-engine link: the OAuth `state` sent to the engine, bound to one user, single use (deleted when used), short-lived."""

    __tablename__ = "account_feed_links"

    state: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    code_verifier: Mapped[str] = mapped_column(Text)  # PKCE verifier, sealed (agora.core.crypto); never returned
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AccountPrivacy(Base, IdMixin, TimestampMixin):
    """Member privacy toggles (privacy checkup). Defaults are the private choice where it matters."""

    __tablename__ = "account_privacy"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    discoverable_by_email: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    search_engine_indexing: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    show_online_status: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    read_receipts: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())


class AccountLifecycle(Base, IdMixin, TimestampMixin):
    """Deactivation and scheduled deletion (30-day grace). `prior_status` is restored on reactivation."""

    __tablename__ = "account_lifecycle"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    prior_status: Mapped[str] = mapped_column(String(16), default="active")
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deletion_scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
