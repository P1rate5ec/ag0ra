"""Functions other modules may call. See README.md."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import service


def hobbyist_tier(db: Session, user_id: str) -> str | None:
    """Quality tier earned by accepted work (newcomer|contributor|regular|trusted), or None without a profile."""
    prof = service.profile_of(db, user_id)
    return prof.tier if prof else None


def export_user_data(db: Session, user_id: str) -> dict:
    return service.export_for(db, user_id)


def delete_user_data(db: Session, user_id: str) -> None:
    service.delete_for(db, user_id)
