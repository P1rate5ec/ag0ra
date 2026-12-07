from __future__ import annotations

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class ScoreProposal(IdMixin, TimestampMixin, Base):
    __tablename__ = "score_proposals"
    model_group_id: Mapped[str] = mapped_column(String(64), index=True)
    data_group_id: Mapped[str] = mapped_column(String(64), index=True)
    pair_key: Mapped[str] = mapped_column(String(140), index=True)
    proposed_by: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    metrics: Mapped[list] = mapped_column(JSONType, default=list)
    sheet_schema: Mapped[dict] = mapped_column(JSONType, default=dict)
    visibility: Mapped[str] = mapped_column(String(16), default="parties")  # parties | public
    # proposed -> approved -> open -> scored -> released -> wiped ; or rejected / cancelled
    status: Mapped[str] = mapped_column(String(16), default="proposed")
    approvals: Mapped[dict] = mapped_column(JSONType, default=dict)  # group_id -> user_id
    session_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    manifests: Mapped[dict] = mapped_column(JSONType, default=dict)  # group_id -> item count (sealed in neutralground)
    sheet: Mapped[dict | None] = mapped_column(JSONType, nullable=True)
    sheet_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    export_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    price_minor: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    deal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
