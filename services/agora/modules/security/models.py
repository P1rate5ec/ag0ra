"""Tables for account security: known sign-in fingerprints (for new-sign-in alerts)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, TimestampMixin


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
