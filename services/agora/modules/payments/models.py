"""Payments tables. Money is always integer minor units (cents, satoshis); never floats.

A wallet is a RECORD of funds held by a licensed partner (Stripe customer balance / Connect account)
or by the group's own BTCPay store. Agora itself never holds customer funds; the ledger here mirrors
what the custodian reports so the app can show balances, splits and who has paid.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class Wallet(Base, IdMixin, TimestampMixin):
    __tablename__ = "payments_wallets"
    __table_args__ = (UniqueConstraint("owner_kind", "owner_id", "currency", name="uq_payments_wallet_owner"),)

    owner_kind: Mapped[str] = mapped_column(String(16), index=True)  # group | user | pool
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    # Who actually holds the money this wallet records: fake | stripe | btcpay
    custodian: Mapped[str] = mapped_column(String(16), default="fake")
    # Bumped by every write; the UPDATE takes a row lock so concurrent charges serialise.
    version: Mapped[int] = mapped_column(Integer, default=0)
    low_threshold_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    grace_days: Mapped[int] = mapped_column(Integer, default=7)
    low_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    grace_expired_notified: Mapped[bool] = mapped_column(Boolean, default=False)


class LedgerTransaction(Base, IdMixin):
    """One balanced posting. Its entries sum to zero. Append-only: never updated or deleted."""

    __tablename__ = "payments_transactions"

    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(16))  # credit | charge | transfer | refund
    memo: Mapped[str] = mapped_column(String(500), default="")
    source: Mapped[str] = mapped_column(String(32), default="manual")
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class LedgerEntry(Base, IdMixin):
    """Double-entry line. `account` is "wallet:<id>" or "external:<source>" / "spend:<what>"."""

    __tablename__ = "payments_ledger_entries"

    transaction_id: Mapped[str] = mapped_column(String(64), index=True)
    account: Mapped[str] = mapped_column(String(120), index=True)
    wallet_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger)  # signed: + into the account, - out of it
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    memo: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class SplitPlan(Base, IdMixin, TimestampMixin):
    __tablename__ = "payments_split_plans"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    wallet_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(200), default="Monthly contribution")
    mode: Mapped[str] = mapped_column(String(16))  # single | equal | custom
    monthly_amount_minor: Mapped[int] = mapped_column(BigInteger)
    payer_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # mode=single
    shares_bps: Mapped[dict] = mapped_column(JSONType, default=dict)  # mode=custom: {user_id: bps}, sum 10000
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(64))


class ContributionRequest(Base, IdMixin, TimestampMixin):
    __tablename__ = "payments_contribution_requests"
    __table_args__ = (UniqueConstraint("plan_id", "period", "user_id", name="uq_payments_contribution"),)

    plan_id: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str] = mapped_column(String(64), index=True)
    wallet_id: Mapped[str] = mapped_column(String(64), index=True)
    period: Mapped[str] = mapped_column(String(7))  # YYYY-MM
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | paid | waived
    paid_by: Mapped[str | None] = mapped_column(String(64), nullable=True)  # user id, or "pool"
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminders_sent: Mapped[int] = mapped_column(Integer, default=0)


class Checkout(Base, IdMixin, TimestampMixin):
    """A hosted checkout (Stripe Checkout Session / BTCPay invoice) that tops up a wallet when paid."""

    __tablename__ = "payments_checkouts"

    wallet_id: Mapped[str] = mapped_column(String(64), index=True)
    payer_user_id: Mapped[str] = mapped_column(String(64), index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    method: Mapped[str] = mapped_column(String(16))  # card | crypto
    provider: Mapped[str] = mapped_column(String(16))  # fake | stripe | btcpay
    provider_ref: Mapped[str] = mapped_column(String(200), default="", index=True)
    url: Mapped[str] = mapped_column(String(1000), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | paid | expired | refunded
    contribution_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
