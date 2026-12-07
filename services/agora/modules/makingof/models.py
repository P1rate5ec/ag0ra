"""The Making Of: stories (timeline snapshot + narrative) and per-item opt-ins for private evidence."""
from __future__ import annotations

from sqlalchemy import String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class MakingofStory(Base, IdMixin, TimestampMixin):
    __tablename__ = "makingof_stories"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    manuscript_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    subject_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft | approved | published | private
    timeline: Mapped[list] = mapped_column(JSONType, default=list)  # snapshot of items
    claims: Mapped[list] = mapped_column(JSONType, default=list)  # [{"text", "refs": [item ids]}]
    draft_source: Mapped[str] = mapped_column(String(12), default="llm")  # llm | template
    rejected_claims: Mapped[list] = mapped_column(JSONType, default=list)
    required_approvers: Mapped[list] = mapped_column(JSONType, default=list)
    approvals: Mapped[list] = mapped_column(JSONType, default=list)
    status_ids: Mapped[list] = mapped_column(JSONType, default=list)


class MakingofOptIn(Base, IdMixin, TimestampMixin):
    """The owner of a private item (vault entry, dead end) agrees to show it in one group's timeline."""

    __tablename__ = "makingof_optins"
    __table_args__ = (UniqueConstraint("owner_id", "item_kind", "item_id", "group_id"),)

    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    item_kind: Mapped[str] = mapped_column(String(16))  # vault | deadend
    item_id: Mapped[str] = mapped_column(String(64))
    group_id: Mapped[str] = mapped_column(String(64), index=True)
