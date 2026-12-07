"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import PMCheckin, PMFeedback, PMInvite, PMPilot


def _rows(db: Session, model, col, uid: str) -> list[dict]:
    return [{c.name: getattr(r, c.name) for c in model.__table__.columns}
            for r in db.execute(select(model).where(col == uid)).scalars()]


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    return {"pilots": _rows(db, PMPilot, PMPilot.maker_id, user_id),
            "checkins": _rows(db, PMCheckin, PMCheckin.author_id, user_id),
            "feedback": _rows(db, PMFeedback, PMFeedback.author_id, user_id),
            "accepted_invites": _rows(db, PMInvite, PMInvite.accepted_by, user_id)}


def delete_user_data(db: Session, user_id: str) -> None:
    for p in db.execute(select(PMPilot).where(PMPilot.maker_id == user_id)).scalars():
        ids = list(db.execute(select(PMInvite.id).where(PMInvite.pilot_id == p.id)).scalars())
        if ids:
            db.execute(delete(PMCheckin).where(PMCheckin.invite_id.in_(ids)))
            db.execute(delete(PMFeedback).where(PMFeedback.invite_id.in_(ids)))
            db.execute(delete(PMInvite).where(PMInvite.id.in_(ids)))
        db.delete(p)
    db.execute(delete(PMCheckin).where(PMCheckin.author_id == user_id))
    db.execute(delete(PMFeedback).where(PMFeedback.author_id == user_id))
    db.flush()
