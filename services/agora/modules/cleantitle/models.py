from __future__ import annotations

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class CleanReport(Base, IdMixin, TimestampMixin):
    """A sealed Clean Title report: what was declared upstream of an item and the conflicts found."""

    __tablename__ = "cleantitle_reports"

    title_id: Mapped[str] = mapped_column(String(64), index=True)
    requested_by: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    intended_use: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(16))  # clean | warnings | conflicts
    report: Mapped[dict] = mapped_column(JSONType, default=dict)
    report_sha256: Mapped[str] = mapped_column(String(64))
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    deal_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
