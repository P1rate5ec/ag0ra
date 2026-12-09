"""Core tables shared by every module: the user identity map and the event log."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, false, text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, IdMixin, JSONType, TimestampMixin
from .ids import utcnow


class User(Base, IdMixin, TimestampMixin):
    """One Agora account and its ids on Keycloak, Zulip and Mastodon (the ID map)."""

    __tablename__ = "users"

    keycloak_sub: Mapped[str | None] = mapped_column(String(128), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(320), index=True)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    orcid: Mapped[str | None] = mapped_column(String(32), index=True)
    zulip_user_id: Mapped[str | None] = mapped_column(String(64))
    mastodon_account_id: Mapped[str | None] = mapped_column(String(64))
    # active | pending | banned | deleted
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    # AI agents are users too (owned by a human) so that every module can treat them as members.
    is_agent: Mapped[bool] = mapped_column(Boolean, default=False)
    owner_user_id: Mapped[str | None] = mapped_column(String(64), index=True)
    # Age, from a one-time birth-date check at sign-up (the date itself is never stored; the founder 2026-12-06):
    # age_checked = 13 or older (may join; under 13 needs parental consent by law), adult_confirmed = 18 or older
    # (may use paid, payment, escrow, contract and payout features).
    adult_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    age_checked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


class EventLog(Base, IdMixin):
    __tablename__ = "event_log"

    type: Mapped[str] = mapped_column(String(100), index=True)
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class EventOutbox(Base, IdMixin):
    """Transactional outbox: a MINIMIZED copy of an event, written in the publisher's transaction and sent to the
    Redis stream only after commit (see agora.core.events). `event_id` is the EventLog id consumers dedupe on."""

    __tablename__ = "event_outbox"

    event_id: Mapped[str] = mapped_column(String(64), index=True)
    type: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    # pending | delivered | dead
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Group(Base, IdMixin, TimestampMixin):
    """A study group. Its chat lives in a private Zulip channel; everything else about it lives here."""

    __tablename__ = "groups"

    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(String(2000), default="")
    zulip_channel_id: Mapped[str | None] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    # AI policy for the group: "humans_only" (default) | "read" (AIs may read) | "post" (AIs may post). Opt-in only.
    ai_policy: Mapped[str] = mapped_column(String(16), default="humans_only", server_default="humans_only")
    # open | archived
    status: Mapped[str] = mapped_column(String(16), default="open")
    kind: Mapped[str] = mapped_column(String(32), default="study")  # study | interview | paper_room | ai_room | ...
    meta: Mapped[dict] = mapped_column(JSONType, default=dict)


class GroupMember(Base, IdMixin):
    __tablename__ = "group_members"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(16), default="member")  # admin | member
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # One ACTIVE membership per (group, user); past memberships (left_at set) stay as history (audit M1).
    __table_args__ = (Index("uq_group_members_active", "group_id", "user_id", unique=True,
                            postgresql_where=text("left_at IS NULL"), sqlite_where=text("left_at IS NULL")),)


class JobRun(Base):
    """One row per periodic job: the DB-backed lock (so two workers never run the same job at once) and last result."""

    __tablename__ = "core_job_runs"
    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    locked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str] = mapped_column(String(16), default="never")  # never | ok | error | missing
    last_error: Mapped[str] = mapped_column(String(500), default="")
    runs: Mapped[int] = mapped_column(default=0)
from . import sideeffects as _sideeffects  # noqa: F401  (registers core_side_effects)
