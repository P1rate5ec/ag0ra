"""Functions other modules may call. See README.md."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import service
from .models import SIDispute


def conflict_reasons(db: Session, candidate_id: str, party_a: str, party_b: str) -> list[str]:
    """Why `candidate_id` is not neutral between the two parties (empty list = no detectable ties)."""
    return service.conflicts(db, candidate_id, party_a, party_b)


def dispute_summary(db: Session, dispute_id: str) -> dict | None:
    d = db.get(SIDispute, dispute_id)
    return service.page(db, d) if d else None


def export_user_data(db: Session, user_id: str) -> dict:
    return service.export_for(db, user_id)


def delete_user_data(db: Session, user_id: str) -> None:
    service.delete_for(db, user_id)
