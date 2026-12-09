"""Moderation tables: blocks, reports (the one queue), actions, appeals, audit log, rate-limit events."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class Block(Base, IdMixin, TimestampMixin):
    __tablename__ = "moderation_blocks"
    __table_args__ = (UniqueConstraint("blocker_id", "blocked_id", name="uq_moderation_block"),)

    blocker_id: Mapped[str] = mapped_column(String(64), index=True)
    blocked_id: Mapped[str] = mapped_column(String(64), index=True)


class Report(Base, IdMixin, TimestampMixin):
    __tablename__ = "moderation_reports"

    reporter_id: Mapped[str | None] = mapped_column(String(64), index=True)  # None = automatic flag
    source: Mapped[str] = mapped_column(String(16), default="user")  # user | auto
    target_kind: Mapped[str] = mapped_column(String(24), index=True)
    target_id: Mapped[str] = mapped_column(String(128), index=True)
    target_user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    reason: Mapped[str] = mapped_column(String(32))
    details: Mapped[str] = mapped_column(Text, default="")
    evidence_ids: Mapped[list] = mapped_column(JSONType, default=list)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open | assigned | resolved
    assigned_to: Mapped[str | None] = mapped_column(String(64))
    resolution: Mapped[str | None] = mapped_column(String(24))
    resolution_note: Mapped[str] = mapped_column(Text, default="")
    resolved_by: Mapped[str | None] = mapped_column(String(64))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Third-pass audit N11. target_user_id is derived on the server from the reported object; what the reporter named
    # is kept apart (unverified, never acted on). A moderator may set the target of a report the server could not bind
    # (target_set_by). Suspensions and bans are two-person: proposed by one staff member, confirmed by another.
    claimed_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_set_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    proposed_action: Mapped[str | None] = mapped_column(String(24), nullable=True)
    proposed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    proposed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ModAction(Base, IdMixin, TimestampMixin):
    """An enforcement action against a user (warn, remove_content, suspend, ban). Appealable once."""

    __tablename__ = "moderation_actions"

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    report_id: Mapped[str | None] = mapped_column(String(64), index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    actor_id: Mapped[str] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    lifted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Appeal(Base, IdMixin, TimestampMixin):
    __tablename__ = "moderation_appeals"
    __table_args__ = (UniqueConstraint("action_id", name="uq_moderation_appeal_action"),)

    action_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open | upheld | overturned
    decided_by: Mapped[str | None] = mapped_column(String(64))
    decision_note: Mapped[str] = mapped_column(Text, default="")


class AuditLog(Base, IdMixin):
    __tablename__ = "moderation_audit"

    actor_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(48), index=True)
    subject_type: Mapped[str] = mapped_column(String(24))
    subject_id: Mapped[str] = mapped_column(String(128), index=True)
    detail: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class RateEvent(Base, IdMixin):
    __tablename__ = "moderation_rate_events"

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# ---------------------------------------------------------------- personal safety controls (no one's speech is removed)
class Mute(Base, IdMixin, TimestampMixin):
    """Hide someone's posts and messages from me. They are not told."""

    __tablename__ = "moderation_mutes"
    __table_args__ = (UniqueConstraint("muter_id", "muted_id", name="uq_moderation_mute"),)

    muter_id: Mapped[str] = mapped_column(String(64), index=True)
    muted_id: Mapped[str] = mapped_column(String(64), index=True)


class Restrict(Base, IdMixin, TimestampMixin):
    """Soft block: their connect requests land silently in my filtered folder. They are not told."""

    __tablename__ = "moderation_restricts"
    __table_args__ = (UniqueConstraint("restricter_id", "restricted_id", name="uq_moderation_restrict"),)

    restricter_id: Mapped[str] = mapped_column(String(64), index=True)
    restricted_id: Mapped[str] = mapped_column(String(64), index=True)


class MutedWord(Base, IdMixin, TimestampMixin):
    __tablename__ = "moderation_muted_words"
    __table_args__ = (UniqueConstraint("user_id", "phrase", name="uq_moderation_muted_word"),)

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    phrase: Mapped[str] = mapped_column(String(100))  # stored lower-cased
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # None = forever


class ContactPrefs(Base, IdMixin, TimestampMixin):
    """Who may send me connect requests. No row = the default (everyone, or shared groups for younger members)."""

    __tablename__ = "moderation_contact_prefs"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    allow: Mapped[str] = mapped_column(String(16), default="everyone")  # everyone | fields | groups | nobody
    outside: Mapped[str] = mapped_column(String(16), default="filter")  # filter | refuse
