"""Governance tables: charters, proposals and votes, disputes and the mediator pool."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from agora.core.db import Base, IdMixin, JSONType, TimestampMixin
from agora.core.ids import utcnow


class GovCharter(Base, IdMixin):
    __tablename__ = "governance_charters"
    __table_args__ = (UniqueConstraint("group_id", "version"),)

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    template: Mapped[str] = mapped_column(String(32), default="standard")
    rules: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="active")  # active | superseded
    adopted_by: Mapped[str] = mapped_column(String(64))  # user id or "vote:<proposal id>"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GovProposal(Base, IdMixin, TimestampMixin):
    __tablename__ = "governance_proposals"

    group_id: Mapped[str] = mapped_column(String(64), index=True)
    proposer_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    title: Mapped[str] = mapped_column(String(300))
    # open | passed | failed | no_quorum | cancelled
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)
    rules: Mapped[dict] = mapped_column(JSONType, default=dict)  # snapshot of quorum / threshold
    eligible: Mapped[list] = mapped_column(JSONType, default=list)  # human member ids when opened
    closes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result: Mapped[dict] = mapped_column(JSONType, default=dict)
    handler_result: Mapped[dict] = mapped_column(JSONType, default=dict)


class GovVote(Base, IdMixin):
    __tablename__ = "governance_votes"
    __table_args__ = (UniqueConstraint("proposal_id", "user_id"),)

    proposal_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64))
    choice: Mapped[str] = mapped_column(String(8))  # yes | no | abstain
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GovMediator(Base, IdMixin):
    """Volunteer mediator pool."""

    __tablename__ = "governance_mediators"

    user_id: Mapped[str] = mapped_column(String(64), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str] = mapped_column(String(500), default="")


class GovDispute(Base, IdMixin, TimestampMixin):
    __tablename__ = "governance_disputes"

    opened_by: Mapped[str] = mapped_column(String(64), index=True)
    group_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    subject_kind: Mapped[str] = mapped_column(String(32))
    subject_id: Mapped[str] = mapped_column(String(128))
    parties: Mapped[list] = mapped_column(JSONType, default=list)
    statement: Mapped[str] = mapped_column(Text)
    money: Mapped[bool] = mapped_column(Boolean, default=False)
    # 1 group vote | 2 mediation | 3 arbitration referral
    step: Mapped[int] = mapped_column(Integer, default=1)
    # group_vote | awaiting_mediator | mediation | resolved | arbitration_referred | unresolved
    status: Mapped[str] = mapped_column(String(24), default="group_vote", index=True)
    proposal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mediator_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    resolution: Mapped[str] = mapped_column(Text, default="")
    responses: Mapped[dict] = mapped_column(JSONType, default=dict)  # user id -> accept | reject
    outcome: Mapped[str] = mapped_column(String(64), default="")
    arbitration_ref: Mapped[str] = mapped_column(String(64), default="")


class GovMediationNote(Base, IdMixin):
    """Private to the mediator; never returned to parties or the group."""

    __tablename__ = "governance_mediation_notes"

    dispute_id: Mapped[str] = mapped_column(String(64), index=True)
    mediator_id: Mapped[str] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
