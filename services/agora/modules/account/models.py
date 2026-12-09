from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint, false, true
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


class AccountAgeRefusal(Base, IdMixin):
    """An under-13 refusal at the age check, so it cannot be retried right away with another date (audit C1).

    Holds only a keyed hash of the sign-in subject and an expiry: never the date, the age, the email or the user id.
    Rows are deleted when they expire (job `account.purge_age_refusals`) or when staff reset the member's age check."""

    __tablename__ = "account_age_refusals"

    subject_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class AccountErasure(Base, IdMixin, TimestampMixin):
    """One tracked account deletion (audit H4). `status` is "complete" only when every step is done."""

    __tablename__ = "account_erasures"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source: Mapped[str] = mapped_column(String(16), default="member")  # member | scheduled | keycloak | staff
    status: Mapped[str] = mapped_column(String(16), default="in_progress", index=True)  # in_progress | complete
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AccountErasureStep(Base, IdMixin, TimestampMixin):
    """One step of an erasure: a module's `user.deleted` handler (run in its own savepoint) or a network step
    (chat scrub, feed delete, Keycloak delete) run through the side-effect outbox."""

    __tablename__ = "account_erasure_steps"
    __table_args__ = (UniqueConstraint("erasure_id", "step", name="uq_account_erasure_steps_erasure_step"),)

    erasure_id: Mapped[str] = mapped_column(String(64), index=True)
    step: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16), default="module")  # module | network
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending | done | failed | skipped
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(String(200), default="")  # exception class only, never content
    side_effect_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AccountWebhookReplay(Base, IdMixin):
    """Keycloak webhook calls already accepted (review safety #9): a digest of the signed timestamp and signature,
    kept for the freshness window, so the same signed call cannot be replayed. No body, no user data."""

    __tablename__ = "account_webhook_replays"

    digest: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
