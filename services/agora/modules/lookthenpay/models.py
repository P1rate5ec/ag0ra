"""Look, Then Pay tables. Agora stores hashes, assertion specs and pass/fail results; never the dataset or key."""
from __future__ import annotations

from sqlalchemy import BigInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class LtpListing(IdMixin, TimestampMixin, Base):
    __tablename__ = "lookthenpay_listings"

    seller_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    descriptor: Mapped[dict] = mapped_column(JSONType, default=dict)  # kind, description, format, licence...
    assertions: Mapped[list] = mapped_column(JSONType, default=list)  # [{id, kind, params}] machine-checkable
    artifact_sha256: Mapped[str] = mapped_column(String(64))
    price_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    state: Mapped[str] = mapped_column(String(16), default="listed", index=True)  # listed | withdrawn


class LtpPurchase(IdMixin, TimestampMixin, Base):
    __tablename__ = "lookthenpay_purchases"

    listing_id: Mapped[str] = mapped_column(String(64), index=True)
    buyer_id: Mapped[str] = mapped_column(String(64), index=True)
    seller_id: Mapped[str] = mapped_column(String(64), index=True)
    # awaiting_deposit -> deposited (deal created, seller signed) -> funded -> exchanged
    #                                                          \-> refunded (check failed; ground wiped)
    # exchange_failed: atomic step rolled back; safe to retry (idempotent) or abandon (refund)
    state: Mapped[str] = mapped_column(String(24), default="awaiting_deposit", index=True)
    deal_id: Mapped[str | None] = mapped_column(String(64), index=True)
    milestone_id: Mapped[str | None] = mapped_column(String(64))
    key_seal_id: Mapped[str | None] = mapped_column(String(64))
    ground_session_id: Mapped[str | None] = mapped_column(String(64))
    ciphertext_location: Mapped[str | None] = mapped_column(Text)
    results: Mapped[dict] = mapped_column(JSONType, default=dict)  # {assertion_id: bool} only
    error: Mapped[str | None] = mapped_column(String(300))
