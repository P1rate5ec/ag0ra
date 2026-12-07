"""Traveling Analysis tables. Agora stores the package hash + manifest (never the data) and the small results
table the data owner's runner returned, which the requester sees only after the owner approves it."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class AnalysisPackage(Base, IdMixin, TimestampMixin):
    __tablename__ = "travelinganalysis_packages"

    requester_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_group_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    data_ref: Mapped[str] = mapped_column(String(200), default="")  # which of the owner's datasets
    code_sha256: Mapped[str] = mapped_column(String(64))
    manifest: Mapped[dict] = mapped_column(JSONType)
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # submitted -> approved | rejected ; approved -> ran (result pending/blocked) -> released | result_rejected
    status: Mapped[str] = mapped_column(String(20), default="submitted", index=True)
    min_count: Mapped[int] = mapped_column(default=10)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    review_note: Mapped[str] = mapped_column(Text, default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AnalysisResult(Base, IdMixin, TimestampMixin):
    __tablename__ = "travelinganalysis_results"

    package_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | blocked | released | rejected
    columns: Mapped[list] = mapped_column(JSONType, default=list)
    rows: Mapped[list | None] = mapped_column(JSONType, nullable=True)  # NULL when blocked/rejected
    suppressed_cells: Mapped[int] = mapped_column(default=0)
    violations: Mapped[list] = mapped_column(JSONType, default=list)
    runner: Mapped[str] = mapped_column(String(32), default="fake")
    run_evidence: Mapped[dict] = mapped_column(JSONType, default=dict)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    seal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AnalysisAudit(Base, IdMixin, TimestampMixin):
    __tablename__ = "travelinganalysis_audit"

    package_id: Mapped[str] = mapped_column(String(64), index=True)
    actor_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
