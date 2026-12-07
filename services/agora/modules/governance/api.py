"""Functions other modules may call."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from . import disputes, service
from .service import register_action  # noqa: F401 - re-exported: register_action(action, handler(db, proposal_dict))


def propose(db: Session, group_id: str, proposer_id: str, action: str, payload: dict[str, Any], title: str) -> dict[str, Any]:
    return service.proposal_dict(db, service.propose(db, group_id, proposer_id, action, payload, title))


def vote_result(db: Session, proposal_id: str) -> dict[str, Any]:
    return service.vote_result(db, proposal_id)


def close_due_votes(db: Session, now: datetime | None = None) -> list[str]:
    return service.close_due_votes(db, now)


def charter_rules(db: Session, group_id: str) -> dict[str, Any]:
    return service.effective_rules(db, group_id)


def open_dispute(db: Session, opened_by: str, subject_kind: str, subject_id: str, parties: list[str], statement: str,
                 group_id: str | None = None, money: bool = False) -> dict[str, Any]:
    d = disputes.open_dispute(db, opened_by, subject_kind, subject_id, parties, statement, group_id, money)
    return disputes.dispute_status(db, d.id)


def dispute_status(db: Session, dispute_id: str) -> dict[str, Any]:
    return disputes.dispute_status(db, dispute_id)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    from sqlalchemy import select

    from .models import GovVote

    votes = db.execute(select(GovVote).where(GovVote.user_id == user_id)).scalars().all()
    return {"votes": [{"proposal_id": v.proposal_id, "choice": v.choice} for v in votes],
            "disputes": disputes.disputes_for(db, user_id)}
