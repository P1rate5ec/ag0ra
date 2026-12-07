"""Functions other modules may call. See README.md."""
from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import service
from .models import ScoreProposal
from .sheet import validate_schema, validate_sheet  # noqa: F401 - re-export


def released_sheet(db: Session, proposal_id: str) -> dict | None:
    """The released sheet (numbers only) or None. Caller checks the viewer: public sheets are open to all."""
    p = db.get(ScoreProposal, proposal_id)
    if p is None or not service.released(p):
        return None
    return {**service.public_dict(p), "visibility": p.visibility, "model_group_id": p.model_group_id,
            "data_group_id": p.data_group_id}


def export_user_data(db: Session, user_id: str) -> dict:
    rows = db.execute(select(ScoreProposal).where(ScoreProposal.proposed_by == user_id)).scalars().all()
    approved = [p for p in db.execute(select(ScoreProposal)).scalars() if user_id in (p.approvals or {}).values()]
    return {"proposed": [{"id": p.id, "title": p.title, "status": p.status} for p in rows],
            "approved": [{"id": p.id, "title": p.title, "status": p.status} for p in approved]}


def delete_user_data(db: Session, user_id: str) -> None:
    db.execute(update(ScoreProposal).where(ScoreProposal.proposed_by == user_id).values(proposed_by="deleted"))
    for p in db.execute(select(ScoreProposal)).scalars():
        if user_id in (p.approvals or {}).values():
            p.approvals = {g: ("deleted" if u == user_id else u) for g, u in p.approvals.items()}
