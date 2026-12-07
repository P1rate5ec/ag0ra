"""Tables for business and startup accounts.

An organisation never gets a list of members. It only ever learns about a member who acted first: a member who
raised a hand on a brief, or who accepted an intro request. Even then it sees the member's pen name and badges.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class BusinessOrg(Base, IdMixin, TimestampMixin):
    __tablename__ = "business_orgs"

    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16), default="startup")  # startup | business
    tagline: Mapped[str] = mapped_column(String(200), default="")
    about: Mapped[str] = mapped_column(Text, default="")
    website: Mapped[str] = mapped_column(String(300), default="")
    location: Mapped[str] = mapped_column(String(120), default="")
    fields: Mapped[list] = mapped_column(JSONType, default=list)
    stage: Mapped[str] = mapped_column(String(16), default="idea")
    team_size: Mapped[int] = mapped_column(Integer, default=1)
    founded_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    looking_for: Mapped[list] = mapped_column(JSONType, default=list)
    plan: Mapped[str] = mapped_column(String(32), default="startup_free")
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active | suspended
    created_by: Mapped[str] = mapped_column(String(64), index=True)


class BusinessSeat(Base, IdMixin, TimestampMixin):
    __tablename__ = "business_seats"

    org_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str] = mapped_column(String(16), default="member")  # owner | admin | member
    accepted: Mapped[bool] = mapped_column(Boolean, default=False)  # the invited person said yes


class BusinessBrief(Base, IdMixin, TimestampMixin):
    """Something the organisation is looking for. Members find briefs; briefs never find members."""

    __tablename__ = "business_briefs"

    org_id: Mapped[str] = mapped_column(String(64), index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text)
    fields: Mapped[list] = mapped_column(JSONType, default=list)
    compensation: Mapped[str] = mapped_column(String(200), default="")  # free text, e.g. "paid, CAD 120/h"
    remote: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)  # open | closed


class BusinessOptIn(Base, IdMixin, TimestampMixin):
    """A member's consent to intro requests from organisations, per category. No row = no contact (CASL-style)."""

    __tablename__ = "business_optins"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    categories: Mapped[list] = mapped_column(JSONType, default=list)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)


class BusinessInterest(Base, IdMixin, TimestampMixin):
    """A member raised a hand on a brief. The org sees the pen name and the note the member wrote, nothing else."""

    __tablename__ = "business_interests"

    brief_id: Mapped[str] = mapped_column(String(64), index=True)
    org_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | accepted | declined | withdrawn
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class BusinessIntro(Base, IdMixin, TimestampMixin):
    """An organisation asking an opted-in member for an intro. Counted against the plan's monthly quota."""

    __tablename__ = "business_intros"

    org_id: Mapped[str] = mapped_column(String(64), index=True)
    sender_id: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    category: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | accepted | declined
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BusinessPlanRequest(Base, IdMixin, TimestampMixin):
    """An org asking to change plan. Staff confirm after billing is set up (no automatic billing yet)."""

    __tablename__ = "business_plan_requests"

    org_id: Mapped[str] = mapped_column(String(64), index=True)
    requested_by: Mapped[str] = mapped_column(String(64))
    plan: Mapped[str] = mapped_column(String(32))
    billing_cycle: Mapped[str] = mapped_column(String(16), default="monthly")  # monthly | annual
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | approved | rejected
