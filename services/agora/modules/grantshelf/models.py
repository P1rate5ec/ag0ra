"""Grant Shelf tables. Documents are client-side encrypted (agora-vault/v1); the server holds ciphertext only."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class GrantApplication(Base, IdMixin, TimestampMixin):
    __tablename__ = "grantshelf_applications"

    lender_id: Mapped[str] = mapped_column(String(64), index=True)
    funder: Mapped[str] = mapped_column(String(200), index=True)
    scheme: Mapped[str] = mapped_column(String(200), index=True)
    year: Mapped[int] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(200), index=True)
    outcome: Mapped[str] = mapped_column(String(16))  # funded | not_funded
    score_band: Mapped[str | None] = mapped_column(String(100), nullable=True)
    audience: Mapped[dict] = mapped_column(JSONType, default=dict)  # {"scope": everyone|connections|field|career_stage, ...}
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | withdrawn


class GrantDoc(Base, IdMixin, TimestampMixin):
    __tablename__ = "grantshelf_docs"

    application_id: Mapped[str] = mapped_column(String(64), index=True)
    part: Mapped[str] = mapped_column(String(24))  # full_text | aims_page | reviewer_summary
    ciphertext: Mapped[str] = mapped_column(Text)
    nonce: Mapped[str] = mapped_column(String(32))
    owner_wrapped_key: Mapped[dict] = mapped_column(JSONType)
    sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    redaction_confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GrantLoan(Base, IdMixin, TimestampMixin):
    __tablename__ = "grantshelf_loans"

    application_id: Mapped[str] = mapped_column(String(64), index=True)
    lender_id: Mapped[str] = mapped_column(String(64), index=True)
    borrower_id: Mapped[str] = mapped_column(String(64), index=True)
    part: Mapped[str] = mapped_column(String(24))
    message: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="requested")  # requested | approved | declined | revoked
    wrapped_key: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    watermark_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    terms_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    thanked: Mapped[bool] = mapped_column(default=False)


class GrantAccess(Base, IdMixin):
    __tablename__ = "grantshelf_access_log"

    loan_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))  # view | denied_expired | denied_revoked | denied_terms | denied_blocked
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
