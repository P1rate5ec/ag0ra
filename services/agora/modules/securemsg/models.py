"""Secure messaging tables. The server holds public keys, opaque ciphertext and the minimum routing data.

No plaintext, no subject, no sender signature (it is inside the ciphertext), no read receipts.
Rows are deleted when the recipient device acknowledges them, or at expiry (see service.purge_expired).
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class SecuremsgDevice(Base, IdMixin, TimestampMixin):
    __tablename__ = "securemsg_devices"

    user_id: Mapped[str] = mapped_column(String(64), index=True)
    suite: Mapped[str] = mapped_column(String(32))  # "agora-e2e/v1" | "openpgp"
    bundle: Mapped[dict | None] = mapped_column(JSONType, nullable=True)  # agora-e2e/v1 public bundle
    openpgp_key: Mapped[str | None] = mapped_column(Text, nullable=True)  # ASCII-armoured PUBLIC key only
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SecuremsgMessage(Base, IdMixin, TimestampMixin):
    __tablename__ = "securemsg_messages"

    conv_id: Mapped[str] = mapped_column(String(64), index=True)  # client-chosen random id, opaque to us
    sender_user_id: Mapped[str] = mapped_column(String(64), index=True)
    mode: Mapped[str] = mapped_column(String(32))
    header: Mapped[dict] = mapped_column(JSONType)  # {v, suite, conv, msg}: nothing else
    nonce: Mapped[str] = mapped_column(String(32), default="")
    ciphertext: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class SecuremsgDelivery(Base, IdMixin):
    __tablename__ = "securemsg_deliveries"

    message_id: Mapped[str] = mapped_column(String(64), index=True)
    recipient_user_id: Mapped[str] = mapped_column(String(64), index=True)
    recipient_device_id: Mapped[str] = mapped_column(String(64), index=True)
    wrapped_key: Mapped[dict | None] = mapped_column(JSONType, nullable=True)  # None in openpgp mode
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
