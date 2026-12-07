"""Favor Loops: offers/needs, proposed loops and their legs. No money, no points."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, EmbeddingType, IdMixin, JSONType, TimestampMixin


class FLItem(Base, IdMixin, TimestampMixin):
    __tablename__ = "favorloops_items"
    user_id: Mapped[str] = mapped_column(String(64), index=True)  # the human owner
    kind: Mapped[str] = mapped_column(String(8))  # offer | need
    category: Mapped[str] = mapped_column(String(32), default="skill")
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSONType, default=list)
    hours: Mapped[float] = mapped_column(Float, default=1.0)
    band: Mapped[str] = mapped_column(String(1), default="S")  # S <=2h, M <=8h, L more
    region: Mapped[str] = mapped_column(String(64), default="")
    remote_ok: Mapped[bool] = mapped_column(Boolean, default=True)
    constraints: Mapped[dict] = mapped_column(JSONType, default=dict)
    embedding: Mapped[list | None] = mapped_column(EmbeddingType(256), nullable=True)
    # draft (agent-made, awaiting human) | open | review (rule check hit, moderator must decide)
    # | reserved (in a proposed/active loop) | used | withdrawn | rejected
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)
    via_agent_id: Mapped[str | None] = mapped_column(String(64))
    review_reasons: Mapped[list] = mapped_column(JSONType, default=list)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FLLoop(Base, IdMixin, TimestampMixin):
    __tablename__ = "favorloops_loops"
    # proposed | active | completed | declined | expired | cancelled
    status: Mapped[str] = mapped_column(String(12), default="proposed", index=True)
    size: Mapped[int] = mapped_column(Integer, default=3)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    run_key: Mapped[str] = mapped_column(String(40), default="")


class FLMember(Base, IdMixin):
    __tablename__ = "favorloops_members"
    loop_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    accepted: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class FLLeg(Base, IdMixin, TimestampMixin):
    __tablename__ = "favorloops_legs"
    loop_id: Mapped[str] = mapped_column(String(64), index=True)
    giver_id: Mapped[str] = mapped_column(String(64), index=True)
    receiver_id: Mapped[str] = mapped_column(String(64), index=True)
    offer_id: Mapped[str] = mapped_column(String(64))
    need_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(8), default="pending")  # pending | done | failed
    note: Mapped[str] = mapped_column(Text, default="")
    assist_id: Mapped[str | None] = mapped_column(String(64))
    assist_error: Mapped[str | None] = mapped_column(String(200))
