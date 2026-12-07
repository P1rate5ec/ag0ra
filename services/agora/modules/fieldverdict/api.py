"""Functions other modules may call. See README.md."""
from __future__ import annotations

import hashlib

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from . import rating, service
from .models import ConflictDeclaration, Matchup, Question

fit_bradley_terry = rating.fit


def leaderboard(db: Session, field: str) -> dict:
    """Public aggregates only (rank, model, vendor, rating, ci, votes); `published` False below the minimums."""
    return service.leaderboard(db, field)


def retire_due(db: Session) -> int:
    """Job: retire questions past their rotation date."""
    return service.retire_due(db)


def export_user_data(db: Session, user_id: str) -> dict:
    qs = db.execute(select(Question).where(Question.owner_id == user_id)).scalars()
    votes = db.execute(select(Matchup).where(Matchup.voter_id == user_id)).scalars()
    conflicts = db.execute(select(ConflictDeclaration).where(ConflictDeclaration.user_id == user_id)).scalars()
    return {"questions": [{"id": q.id, "field": q.field, "status": q.status,
                           "text": service._dec(q.nonce, q.ciphertext, q.id)} for q in qs],
            "votes": [{"matchup_id": m.id, "field": m.field, "choice": m.choice} for m in votes],
            "conflicts": [c.vendor for c in conflicts]}


def delete_user_data(db: Session, user_id: str) -> None:
    """Questions are the contributor's private work: retired and erased. Votes stay as anonymous aggregates."""
    for q in db.execute(select(Question).where(Question.owner_id == user_id)).scalars():
        q.status, q.ciphertext, q.owner_id = "retired", b"", "deleted"
    db.execute(update(Matchup).where(Matchup.voter_id == user_id).values(voter_id="deleted:" + hashlib.sha256(user_id.encode()).hexdigest()[:16]))
    db.execute(delete(ConflictDeclaration).where(ConflictDeclaration.user_id == user_id))
