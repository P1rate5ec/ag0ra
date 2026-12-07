"""Tables for "Unfinished Business": exit interviews and privately listed stalled projects."""
from __future__ import annotations

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class HandoverInterview(Base, IdMixin, TimestampMixin):
    """An AI exit interview with a leaver. Only the leaver sees it until they approve the handover document."""

    __tablename__ = "handover_interviews"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    leaver_id: Mapped[str] = mapped_column(String(64), index=True)
    # open | review | approved | declined
    status: Mapped[str] = mapped_column(String(16), default="open")
    # [{"q": str, "a": str | None, "kind": "base" | "followup"}]
    turns: Mapped[list] = mapped_column(JSONType, default=list)
    draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    draft_by_ai: Mapped[bool] = mapped_column(default=False)


class HandoverProject(Base, IdMixin, TimestampMixin):
    """A stalled project a group lists privately to find someone who can finish it."""

    __tablename__ = "handover_projects"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text, default="")
    skills: Mapped[list] = mapped_column(JSONType, default=list)
    credit_offered: Mapped[str] = mapped_column(String(1000), default="")
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed


class HandoverMatch(Base, IdMixin, TimestampMixin):
    __tablename__ = "handover_matches"

    project_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    # offered | interested | terms_proposed | agreed | declined
    status: Mapped[str] = mapped_column(String(16), default="offered")
    terms: Mapped[str | None] = mapped_column(Text, nullable=True)
    proposed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ledger_entry_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
