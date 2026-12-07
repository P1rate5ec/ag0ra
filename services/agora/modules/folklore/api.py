"""Functions other modules may call. See README.md."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import service
from .models import FolkloreReport, Review, Statement


def flag_enabled() -> bool:
    return service.flag_enabled()


def visible_entries(db: Session, scope_kind: str = "", scope_name: str = "") -> list[dict[str, Any]]:
    """Entries members may see: text, scope, confirmation band. Never who submitted or confirmed."""
    return service.entries(db, scope_kind, scope_name)


def run_maintenance(db: Session) -> dict[str, int]:
    """Batch job (schedule daily): applies thresholds, decay and re-confirmation asks."""
    return service.run_maintenance(db)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    return {
        "statements": service.mine(db, user_id),
        "votes": [{"statement_id": r.statement_id, "vote": r.vote,
                   "voted_at": r.voted_at.isoformat() if r.voted_at else None}
                  for r in db.execute(select(Review).where(Review.reviewer_id == user_id)).scalars()],
        "reports": [{"statement_id": r.statement_id, "reason": r.reason}
                    for r in db.execute(select(FolkloreReport).where(FolkloreReport.reporter_id == user_id)).scalars()],
    }


def delete_user_data(db: Session, user_id: str) -> None:
    """Deletes own statements (and their reviews), own votes and reports. Counts are recomputed at next maintenance."""
    own = list(db.execute(select(Statement.id).where(Statement.submitter_id == user_id)).scalars())
    if own:
        db.execute(delete(Review).where(Review.statement_id.in_(own)))
        db.execute(delete(FolkloreReport).where(FolkloreReport.statement_id.in_(own)))
        db.execute(delete(Statement).where(Statement.id.in_(own)))
    db.execute(delete(Review).where(Review.reviewer_id == user_id))
    db.execute(delete(FolkloreReport).where(FolkloreReport.reporter_id == user_id))
    db.flush()
