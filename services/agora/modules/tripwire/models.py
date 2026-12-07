"""Tripwire tables: operator kill switches, honeytokens (hashes only), their hits, and decoy groups."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class TripwireSwitch(Base, IdMixin, TimestampMixin):
    """One kill switch. A missing row means off."""

    __tablename__ = "tripwire_switches"

    name: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    on: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(String(500), default="")
    set_by: Mapped[str] = mapped_column(String(64), default="")
    set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TripwireHoneytoken(Base, IdMixin, TimestampMixin):
    """A decoy credential. Only its SHA-256 is stored, never the secret itself."""

    __tablename__ = "tripwire_honeytokens"

    kind: Mapped[str] = mapped_column(String(32))  # agent_token | api_key | s3_key | ssh_key | webhook_secret
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    prefix: Mapped[str] = mapped_column(String(16), index=True)
    placement: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(64), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class TripwireHit(Base, IdMixin, TimestampMixin):
    """Someone presented a honeytoken (or touched decoy content). Never holds the secret or a full IP address."""

    __tablename__ = "tripwire_hits"

    source: Mapped[str] = mapped_column(String(16), default="honeytoken")  # honeytoken | decoy_group
    honeytoken_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    decoy_group_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    placement: Mapped[str] = mapped_column(String(200), default="")
    ip_prefix: Mapped[str] = mapped_column(String(64), default="")  # IPv4 /24 or IPv6 /48
    ip_hash: Mapped[str] = mapped_column(String(32), default="")  # keyed HMAC, first 32 hex chars
    path: Mapped[str] = mapped_column(String(300), default="")
    user_agent: Mapped[str] = mapped_column(String(300), default="")
    actor_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    response: Mapped[dict] = mapped_column(JSONType, default=dict)


class TripwireDecoyGroup(Base, IdMixin, TimestampMixin):
    """A group id marked as a decoy (canary). Real members never see it; any access is suspicious."""

    __tablename__ = "tripwire_decoy_groups"

    group_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    label: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(64), default="")
