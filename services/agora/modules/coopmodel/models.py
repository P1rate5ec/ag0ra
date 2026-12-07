from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class CMCoop(Base, IdMixin, TimestampMixin):
    __tablename__ = "coopmodel_coops"
    name: Mapped[str] = mapped_column(String(200))
    purpose: Mapped[str] = mapped_column(String(2000), default="")
    base_model: Mapped[str] = mapped_column(String(200), default="")
    council_group_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # reps vote here via governance
    created_by: Mapped[str] = mapped_column(String(64), index=True)
    rulebook: Mapped[dict] = mapped_column(JSONType)
    training_location: Mapped[dict] = mapped_column(JSONType, default=dict)  # {kind: workspace|neutral_ground, ref}
    status: Mapped[str] = mapped_column(String(16), default="active")


class CMMember(Base, IdMixin, TimestampMixin):
    __tablename__ = "coopmodel_members"
    __table_args__ = (UniqueConstraint("coop_id", "group_id"),)
    coop_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    rep_user_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending | active | left
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CMContribution(Base, IdMixin, TimestampMixin):
    """A dataset descriptor with a hash. The data itself never passes through Agora."""

    __tablename__ = "coopmodel_contributions"
    coop_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    submitted_by: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(200))
    descriptor: Mapped[dict] = mapped_column(JSONType, default=dict)
    sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    weight: Mapped[int] = mapped_column(Integer, default=1)  # contribution units, e.g. records
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | withdrawn


class CMRound(Base, IdMixin, TimestampMixin):
    __tablename__ = "coopmodel_rounds"
    coop_id: Mapped[str] = mapped_column(String(64), index=True)
    number: Mapped[int] = mapped_column(Integer)
    proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    location: Mapped[dict] = mapped_column(JSONType, default=dict)
    contribution_ids: Mapped[list] = mapped_column(JSONType, default=list)
    weights: Mapped[dict] = mapped_column(JSONType, default=dict)  # group_id -> units in this round
    job_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | done


class CMModelVersion(Base, IdMixin, TimestampMixin):
    __tablename__ = "coopmodel_versions"
    __table_args__ = (UniqueConstraint("coop_id", "version"),)
    coop_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    round_id: Mapped[str] = mapped_column(String(64))
    sha256: Mapped[str] = mapped_column(String(64))
    shares: Mapped[dict] = mapped_column(JSONType)  # group_id -> basis points, sums to 10000
    register_history: Mapped[list] = mapped_column(JSONType, default=list)
    status: Mapped[str] = mapped_column(String(16), default="trained")  # trained | released
    licence: Mapped[str] = mapped_column(String(64), default="")
    ip_record_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class CMLicense(Base, IdMixin, TimestampMixin):
    __tablename__ = "coopmodel_licenses"
    coop_id: Mapped[str] = mapped_column(String(64), index=True)
    version_id: Mapped[str] = mapped_column(String(64), index=True)
    licensee: Mapped[str] = mapped_column(String(300))
    terms: Mapped[str] = mapped_column(Text, default="")
    proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class CMStatement(Base, IdMixin, TimestampMixin):
    """A revenue distribution statement. A computation only: no money moves here."""

    __tablename__ = "coopmodel_statements"
    coop_id: Mapped[str] = mapped_column(String(64), index=True)
    version_id: Mapped[str] = mapped_column(String(64), index=True)
    period: Mapped[str] = mapped_column(String(64), default="")
    amount_minor: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    reserve_minor: Mapped[int] = mapped_column(Integer, default=0)
    lines: Mapped[list] = mapped_column(JSONType, default=list)
    proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
