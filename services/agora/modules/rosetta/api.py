"""Functions other modules may call."""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import service
from .models import RosettaFeedback, RosettaReport


def blind_spot_report(db: Session, user_id: str) -> dict | None:
    """The stored report (generating it on first use). None when the user has no profile text to work from
    or the report could not be produced (for example the AI budget is spent), and when the user has not opted in to
    AI features (nothing is generated then)."""
    if not service.ai_opted_in(db, user_id):
        return None
    row = service.get_row(db, user_id)
    if row is None:
        try:
            row = service.generate(db, user_id)
        except Exception:  # noqa: BLE001
            return None
    return service.report_dict(row)


def export_user_data(db: Session, user_id: str) -> dict:
    row = service.get_row(db, user_id)
    fb = db.execute(select(RosettaFeedback).where(RosettaFeedback.user_id == user_id)).scalars().all()
    return {"report": service.report_dict(row) if row else None,
            "feedback": [{"item_key": f.item_key, "verdict": f.verdict} for f in fb]}


def delete_user_data(db: Session, user_id: str) -> None:
    db.execute(delete(RosettaFeedback).where(RosettaFeedback.user_id == user_id))
    db.execute(delete(RosettaReport).where(RosettaReport.user_id == user_id))
    db.flush()
