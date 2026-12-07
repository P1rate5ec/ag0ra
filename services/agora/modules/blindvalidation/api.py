"""Functions other modules may call (Blind Validation)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import service

PAYMENT_RULE = service.PAYMENT_RULE


def study_status(db: Session, study_id: str) -> dict:
    """No permission check: callers must check the viewer is the team or the lab."""
    return service.to_dict(service.get_study(db, study_id), None)


def lab_conflicts(db: Session, team_id: str, lab_id: str) -> list[str]:
    return service.lab_conflicts(db, team_id, lab_id)


def delete_user_data(db: Session, user_id: str) -> None:
    service.delete_user_data(db, user_id)
