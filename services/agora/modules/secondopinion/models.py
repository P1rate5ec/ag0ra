"""Second Opinion tables: expert registry, escalations, candidates, answers, audit trail."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin


class Expert(Base, IdMixin, TimestampMixin):
    """A person who opted in to answer outside questions."""

    __tablename__ = "secondopinion_experts"

    user_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    fields: Mapped[list] = mapped_column(JSONType, default=list)
    price_minor: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    available: Mapped[bool] = mapped_column(Boolean, default=True)
    availability_note: Mapped[str] = mapped_column(String(300), default="")
    institution: Mapped[str] = mapped_column(String(300), default="")  # self-declared, used by conflict filters
    accepts_confidential: Mapped[bool] = mapped_column(Boolean, default=True)
    # topic-evidence summary computed from integrations.api.works_for: {n_works, fields_evidence: {field: {n, titles}}}
    evidence: Mapped[dict] = mapped_column(JSONType, default=dict)
    answers_count: Mapped[int] = mapped_column(Integer, default=0)
    accepted_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    disputes_count: Mapped[int] = mapped_column(Integer, default=0)
    total_response_seconds: Mapped[float] = mapped_column(Float, default=0.0)


class Escalation(Base, IdMixin, TimestampMixin):
    __tablename__ = "secondopinion_escalations"

    requester_id: Mapped[str] = mapped_column(String(64), index=True)  # the human who answers for it
    agent_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    group_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    question: Mapped[str] = mapped_column(Text)
    teaser: Mapped[str] = mapped_column(String(500), default="")
    context_kind: Mapped[str] = mapped_column(String(64), default="other")
    context_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    confidential: Mapped[bool] = mapped_column(Boolean, default=True)
    max_price_minor: Mapped[int] = mapped_column(Integer, default=0)
    exclude_institutions: Mapped[list] = mapped_column(JSONType, default=list)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # team | experts | claimed | answered | accepted | rejected | expired | cancelled
    state: Mapped[str] = mapped_column(String(16), default="team", index=True)
    step_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    claimed_by: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    claimed_step: Mapped[str | None] = mapped_column(String(16), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confidentiality_agreed: Mapped[bool] = mapped_column(Boolean, default=False)
    price_minor: Mapped[int] = mapped_column(Integer, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    # none | needs_human_approval | authorized | deal_created | release_requested | released | disputed
    payment_state: Mapped[str] = mapped_column(String(24), default="none")
    deal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    accepted: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    accepted_by: Mapped[str | None] = mapped_column(String(16), nullable=True)  # requester | auto
    decision_reason: Mapped[str] = mapped_column(String(2000), default="")
    helpful: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class Candidate(Base, IdMixin, TimestampMixin):
    __tablename__ = "secondopinion_candidates"

    escalation_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    step: Mapped[str] = mapped_column(String(16))  # team | experts
    score: Mapped[float] = mapped_column(Float, default=0.0)
    why: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="notified")  # notified | declined | claimed | closed


class Answer(Base, IdMixin, TimestampMixin):
    __tablename__ = "secondopinion_answers"

    escalation_id: Mapped[str] = mapped_column(String(64), index=True)
    responder_id: Mapped[str] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    references: Mapped[list] = mapped_column(JSONType, default=list)


class AuditEvent(Base, IdMixin):
    __tablename__ = "secondopinion_audit"

    escalation_id: Mapped[str] = mapped_column(String(64), index=True)
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    action: Mapped[str] = mapped_column(String(48))
    details: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
