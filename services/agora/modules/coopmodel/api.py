"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import calc, service
from .models import CMContribution, CMCoop, CMMember, CMModelVersion


def ownership(db: Session, version_id: str) -> dict[str, Any] | None:
    """{version_id, coop_id, shares_bps: {group_id: bps}, total_bps: 10000} for a model version."""
    v = db.get(CMModelVersion, version_id)
    return {"version_id": v.id, "coop_id": v.coop_id, "shares_bps": v.shares, "total_bps": sum(v.shares.values())} if v else None


def revenue_statement(db: Session, version_id: str, amount_minor: int) -> dict[str, Any] | None:
    """Pure computation of a distribution (no money moves, nothing stored)."""
    v = db.get(CMModelVersion, version_id)
    coop = db.get(CMCoop, v.coop_id) if v else None
    if v is None or coop is None:
        return None
    reserve, lines = calc.revenue_lines(amount_minor, coop.rulebook["revenue_split_bps"]["reserve"], v.shares)
    return {"reserve_minor": reserve, "lines": lines, "statement": service.STATEMENT}


def _rows(db: Session, model, col, uid: str) -> list[dict]:
    return [{c.name: getattr(r, c.name) for c in model.__table__.columns}
            for r in db.execute(select(model).where(col == uid)).scalars()]


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    return {"statement": service.STATEMENT, "coops_created": _rows(db, CMCoop, CMCoop.created_by, user_id),
            "memberships_as_rep": _rows(db, CMMember, CMMember.rep_user_id, user_id),
            "contributions": _rows(db, CMContribution, CMContribution.submitted_by, user_id)}


def delete_user_data(db: Session, user_id: str) -> None:
    """Contribution hashes stay (co-owned model history); the submitter is detached and the descriptor name is kept."""
    for c in db.execute(select(CMContribution).where(CMContribution.submitted_by == user_id)).scalars():
        c.submitted_by = "deleted"
    db.flush()
