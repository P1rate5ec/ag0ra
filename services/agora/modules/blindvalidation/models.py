"""Blind Validation tables: ids and hashes of seals; the sealed contents live in the seal module."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class BvStudy(IdMixin, TimestampMixin, Base):
    __tablename__ = "blindvalidation_studies"

    team_id: Mapped[str] = mapped_column(String(64), index=True)  # the AI team's human lead (pays)
    title: Mapped[str] = mapped_column(String(200))
    field: Mapped[str] = mapped_column(String(100), default="")
    price_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    # draft -> prediction_sealed -> lab_invited -> lab_accepted -> protocol_sealed -> protocol_agreed
    #   -> funded (via escrow) -> opened (result in, both seals released together) ; cancelled
    state: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    prediction_seal_id: Mapped[str | None] = mapped_column(String(64))
    protocol_seal_id: Mapped[str | None] = mapped_column(String(64))
    protocol_sha256: Mapped[str | None] = mapped_column(String(64))
    lab_id: Mapped[str | None] = mapped_column(String(64), index=True)
    deal_id: Mapped[str | None] = mapped_column(String(64), index=True)
    milestone_id: Mapped[str | None] = mapped_column(String(64))
    result_seal_id: Mapped[str | None] = mapped_column(String(64))
    result_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome_seal_id: Mapped[str | None] = mapped_column(String(64))
    publish_consent: Mapped[dict] = mapped_column(JSONType, default=dict)  # {"team": bool, "lab": bool}
    published: Mapped[bool] = mapped_column(Boolean, default=False)
