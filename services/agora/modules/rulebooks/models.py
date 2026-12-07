from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Rulebook(Base, IdMixin, TimestampMixin):
    """A group's agreement on who owns what. Status: proposed | active | superseded | rejected."""

    __tablename__ = "rulebooks_rulebooks"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    template: Mapped[str] = mapped_column(String(32))
    params: Mapped[dict] = mapped_column(JSONType, default=dict)
    version: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(16), default="proposed", index=True)
    proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    proposed_by: Mapped[str] = mapped_column(String(64))


class Objection(Base, IdMixin, TimestampMixin):
    """A member objects to default owners computed for a new title, within the window."""

    __tablename__ = "rulebooks_objections"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    title_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    reason: Mapped[str] = mapped_column(Text, default="")


class MemberExit(Base, IdMixin):
    __tablename__ = "rulebooks_exits"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    rule: Mapped[str] = mapped_column(String(32))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
