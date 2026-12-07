"""Functions other modules may call. See README.md."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import service
from .models import MHStudy


def study_summary(db: Session, study_id: str) -> dict | None:
    s = db.get(MHStudy, study_id)
    return service.public_view(db, s) if s and s.status != "draft" else None


def release_due(db: Session) -> int:
    """Job: release every study whose deadline has passed or whose labs are all in. Returns number released."""
    n = 0
    for s in db.execute(select(MHStudy).where(MHStudy.status == "recruiting")).scalars().all():
        ok, _ = service.release_ready(db, s)
        if ok and service.submissions(db, s.id):
            service.release(db, s)
            n += 1
    return n


def export_user_data(db: Session, user_id: str) -> dict:
    return service.export_for(db, user_id)


def delete_user_data(db: Session, user_id: str) -> None:
    service.delete_for(db, user_id)
