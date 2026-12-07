"""If We Vanish tables. Agora stores hashes, seal ids and a ciphertext LOCATION; never the model or a raw key."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class IwvDeposit(IdMixin, TimestampMixin, Base):
    __tablename__ = "ifwevanish_deposits"

    company_id: Mapped[str] = mapped_column(String(64), index=True)  # the company's human owner/admin
    title: Mapped[str] = mapped_column(String(200))
    artifact_sha256: Mapped[str] = mapped_column(String(64))
    artifact_seal_id: Mapped[str | None] = mapped_column(String(64))
    ciphertext_location: Mapped[dict] = mapped_column(JSONType, default=dict)  # {uri, provider, size, notes}
    key_seal_id: Mapped[str | None] = mapped_column(String(64))
    release_agents: Mapped[list] = mapped_column(JSONType, default=list)  # user ids
    k: Mapped[int] = mapped_column(Integer, default=2)
    arbiter_id: Mapped[str | None] = mapped_column(String(64))  # may declare a breach
    version: Mapped[int] = mapped_column(Integer, default=1)
    heartbeat_days: Mapped[int] = mapped_column(Integer, default=30)
    challenge_days: Mapped[int] = mapped_column(Integer, default=14)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # active -> release_pending (challenge window) -> releasable (window over) -> released ; cancelled
    state: Mapped[str] = mapped_column(String(20), default="active", index=True)
    trigger: Mapped[dict] = mapped_column(JSONType, default=dict)  # {kind, by, evidence, at}
    challenge_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    history: Mapped[list] = mapped_column(JSONType, default=list)


class IwvVersion(IdMixin, TimestampMixin, Base):
    __tablename__ = "ifwevanish_versions"

    deposit_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text, default="")


class IwvBeneficiary(IdMixin, TimestampMixin, Base):
    __tablename__ = "ifwevanish_beneficiaries"

    deposit_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    licence_ref: Mapped[str] = mapped_column(String(200), default="")
    active_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
