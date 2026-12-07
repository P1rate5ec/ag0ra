"""Tables for the Pro-Am Bridge: hobbyist profiles, scientist requests, claims, submissions, credit."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class PAProfile(Base, IdMixin, TimestampMixin):
    __tablename__ = "proam_profiles"
    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    skills: Mapped[list] = mapped_column(JSONType, default=list)
    equipment: Mapped[list] = mapped_column(JSONType, default=list)  # [{"kind", "detail"}]
    region: Mapped[str] = mapped_column(String(40), default="")  # coarse only, e.g. "CA-ON"
    bio: Mapped[str] = mapped_column(String(1000), default="")
    visible: Mapped[bool] = mapped_column(Boolean, default=True)
    accepted_count: Mapped[int] = mapped_column(Integer, default=0)
    submitted_count: Mapped[int] = mapped_column(Integer, default=0)
    tier: Mapped[str] = mapped_column(String(16), default="newcomer")


class PARequest(Base, IdMixin, TimestampMixin):
    __tablename__ = "proam_requests"
    requester_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(24))  # observation | build | data_collection | field_recording
    specs: Mapped[str] = mapped_column(Text, default="")
    data_format: Mapped[dict] = mapped_column(JSONType, default=dict)
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    region: Mapped[str] = mapped_column(String(40), default="")
    required_equipment: Mapped[list] = mapped_column(JSONType, default=list)
    required_skills: Mapped[list] = mapped_column(JSONType, default=list)
    credit_type: Mapped[str] = mapped_column(String(24), default="acknowledgement")
    credit_group_id: Mapped[str | None] = mapped_column(String(64))
    pay_amount_minor: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    safety_notes: Mapped[str] = mapped_column(Text, default="")
    declared_hazards: Mapped[bool] = mapped_column(Boolean, default=False)
    declared_human_subjects: Mapped[bool] = mapped_column(Boolean, default=False)
    declared_protected_species: Mapped[bool] = mapped_column(Boolean, default=False)
    max_takers: Mapped[int] = mapped_column(Integer, default=3)
    # pending_review | open | blocked | closed
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    review_reasons: Mapped[list] = mapped_column(JSONType, default=list)
    review_note: Mapped[str] = mapped_column(String(500), default="")
    reviewed_by: Mapped[str | None] = mapped_column(String(64))


class PAClaim(Base, IdMixin, TimestampMixin):
    __tablename__ = "proam_claims"
    request_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    note: Mapped[str] = mapped_column(String(500), default="")
    # pending | assigned | declined | withdrawn | accepted
    status: Mapped[str] = mapped_column(String(16), default="pending")
    escrow_deal_id: Mapped[str | None] = mapped_column(String(64))


class PASubmission(Base, IdMixin):
    __tablename__ = "proam_submissions"
    claim_id: Mapped[str] = mapped_column(String(64), index=True)
    request_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    metadata_: Mapped[dict] = mapped_column("metadata", JSONType, default=dict)
    notes: Mapped[str] = mapped_column(String(3000), default="")
    links: Mapped[list] = mapped_column(JSONType, default=list)
    status: Mapped[str] = mapped_column(String(16), default="submitted")  # submitted | accepted | rejected
    review_note: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PACredit(Base, IdMixin):
    __tablename__ = "proam_credits"
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    request_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(300))
    credit_type: Mapped[str] = mapped_column(String(24))
    ledger_logged: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
