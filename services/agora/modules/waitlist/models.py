"""Waitlist tables. One row per address that asked to join; never an IP address, never a token in clear.

An unsubscribe deletes the row (the address with it) and adds one to the anonymous `unsubscribed` counter.
An unconfirmed row is deleted when its confirmation window ends (counter `expired`).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, TimestampMixin


class WaitlistEntry(Base, IdMixin, TimestampMixin):
    __tablename__ = "waitlist_entries"

    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)  # normalised (service.normalise_email)
    field: Mapped[str] = mapped_column(String(32), index=True)  # a key of wording.FIELDS
    field_other: Mapped[str | None] = mapped_column(String(60), nullable=True)  # only with field == "other"
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending | claimed | handed_off | confirmed (jobs.py)
    lang: Mapped[str] = mapped_column(String(5), default="en")  # language of the consent text shown and the e-mail
    # CASL express consent: the exact wording (version key into wording.CONSENT), when, and who asked for it.
    consent_version: Mapped[str] = mapped_column(String(40))
    consent_sender: Mapped[str] = mapped_column(String(500))
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Double opt-in. The token is created when the single confirmation e-mail is sent; only its SHA-256 is kept.
    confirm_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)  # pending rows only
    confirmation_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WaitlistCounter(Base, IdMixin, TimestampMixin):
    """Anonymous totals kept after rows are deleted (`unsubscribed`, `expired`). A name and a number, nothing else."""

    __tablename__ = "waitlist_counters"

    name: Mapped[str] = mapped_column(String(32), unique=True)
    value: Mapped[int] = mapped_column(Integer, default=0)
