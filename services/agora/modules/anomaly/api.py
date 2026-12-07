"""Functions other modules may call."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import service
from .models import AnomalyEntry, AnomalyMatch


def find_matches(db: Session, now: datetime | None = None) -> int:
    """Run the matching job (worker/cron). Returns the number of new matches."""
    return service.find_matches(db, now)


def export_user_data(db: Session, user_id: str) -> dict:
    entries = db.execute(select(AnomalyEntry).where(AnomalyEntry.creator_id == user_id,
                                                    AnomalyEntry.status == "active")).scalars().all()
    matches = db.execute(select(AnomalyMatch).where(or_(AnomalyMatch.user_a == user_id, AnomalyMatch.user_b == user_id))).scalars()
    return {"entries": [service.entry_dict(db, e) for e in entries],
            "matches": [service.match_dict(db, m, user_id) for m in matches]}


def delete_user_data(db: Session, user_id: str) -> None:
    """Entry content is erased; seals (bare hashes) remain."""
    for e in db.execute(select(AnomalyEntry).where(AnomalyEntry.creator_id == user_id)).scalars().all():
        service.delete(e=e, db=db)
        e.creator_id = "deleted"
    for m in db.execute(select(AnomalyMatch).where(or_(AnomalyMatch.user_a == user_id, AnomalyMatch.user_b == user_id))).scalars():
        m.status = "closed"
    db.flush()
