"""Tables for account security: known sign-in fingerprints (for new-sign-in alerts)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class LoginFingerprint(Base, IdMixin, TimestampMixin):
    """One coarse "where/what" a member has signed in from. `fingerprint` is a keyed hash of browser family + OS +
    the hashed IP prefix (never a raw IP or user agent); `label` is only the coarse text, e.g. "Firefox on Linux"."""
    __tablename__ = "security_login_fingerprints"
    __table_args__ = (UniqueConstraint("user_id", "fingerprint", name="uq_security_fp_user"),)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(80), default="")
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    seen_count: Mapped[int] = mapped_column(Integer, default=1)


class KeycloakEventFeed(Base, IdMixin, TimestampMixin):
    """Where Agora's sign-in alerts get Keycloak's events from (third-pass audit N16), one row per source:
    "poll" (the worker reads Keycloak's stored events through the admin API) or "webhook" (an event-listener SPI
    posting to /v1/account/keycloak/events). `cursor_ms` is the newest event time already handled (poll only);
    `last_ok_at` is when the source last worked, so the security page can say truthfully whether alerts are on."""
    __tablename__ = "security_event_feeds"
    source: Mapped[str] = mapped_column(String(16), unique=True)
    cursor_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    seen_ids: Mapped[list] = mapped_column(JSONType, default=list)  # event ids handled AT cursor_ms (dedupe)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(String(120), default="")  # exception class / status only
