"""Escrow tables. Agora stores deal state, evidence hashes and PUBLIC keys only; never funds, never private keys."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class EscrowDeal(IdMixin, TimestampMixin, Base):
    __tablename__ = "escrow_deals"

    created_by: Mapped[str] = mapped_column(String(64), index=True)
    buyer_id: Mapped[str | None] = mapped_column(String(64), index=True)  # a user, or the acting admin of a group
    buyer_group_id: Mapped[str | None] = mapped_column(String(64), index=True)
    seller_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    purpose: Mapped[str] = mapped_column(String(32), default="other")
    rail: Mapped[str] = mapped_column(String(16), default="card")  # card | crypto
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    total_minor: Mapped[int] = mapped_column(BigInteger)
    fee_bps: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    buyer_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seller_signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # card rail
    provider: Mapped[str | None] = mapped_column(String(32))
    hold_ref: Mapped[str | None] = mapped_column(String(128))
    seller_account: Mapped[str | None] = mapped_column(String(128))  # partner's connected-account id
    # crypto rail (public data only)
    network: Mapped[str | None] = mapped_column(String(16))
    buyer_pubkey: Mapped[str | None] = mapped_column(String(66))
    seller_pubkey: Mapped[str | None] = mapped_column(String(66))
    agora_pubkey: Mapped[str | None] = mapped_column(String(66))
    agora_key_ref: Mapped[str | None] = mapped_column(String(200))  # KMS/HSM reference, never key material
    witness_script: Mapped[str | None] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(String(100))
    descriptor: Mapped[str | None] = mapped_column(Text)
    # disputes / compliance
    dispute_id: Mapped[str | None] = mapped_column(String(64), index=True)
    group_vote_id: Mapped[str | None] = mapped_column(String(64))
    kyc_cleared: Mapped[bool] = mapped_column(Boolean, default=False)
    outcome: Mapped[str | None] = mapped_column(String(24))
    meta: Mapped[dict] = mapped_column(JSONType, default=dict)


class EscrowMilestone(IdMixin, TimestampMixin, Base):
    __tablename__ = "escrow_milestones"

    deal_id: Mapped[str] = mapped_column(ForeignKey("escrow_deals.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    description: Mapped[str] = mapped_column(Text, default="")
    condition: Mapped[str] = mapped_column(String(24), default="both_sign_off")
    condition_params: Mapped[dict] = mapped_column(JSONType, default=dict)
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(24), default="pending")
    evidence: Mapped[dict] = mapped_column(JSONType, default=dict)
    payout: Mapped[dict] = mapped_column(JSONType, default=dict)


class EscrowEvent(IdMixin, TimestampMixin, Base):
    """Append-only audit trail; `idem_key` makes each transition idempotent."""

    __tablename__ = "escrow_events"
    __table_args__ = (UniqueConstraint("deal_id", "idem_key", name="uq_escrow_event_idem"),)

    deal_id: Mapped[str] = mapped_column(String(64), index=True)
    actor_id: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(40))
    from_state: Mapped[str | None] = mapped_column(String(24))
    to_state: Mapped[str | None] = mapped_column(String(24))
    idem_key: Mapped[str | None] = mapped_column(String(128))
    data: Mapped[dict] = mapped_column(JSONType, default=dict)


class EscrowDispute(IdMixin, TimestampMixin, Base):
    """Local fallback when the governance module is unavailable."""

    __tablename__ = "escrow_disputes"

    deal_id: Mapped[str] = mapped_column(String(64), index=True)
    opened_by: Mapped[str] = mapped_column(String(64))
    statement: Mapped[str] = mapped_column(Text, default="")
    mediator_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="open")
    resolution: Mapped[dict] = mapped_column(JSONType, default=dict)
