"""Functions other modules may call."""
from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import contributions as _c
from . import credit as _credit
from .models import LedgerContribution, LedgerReview, LedgerSignature


def log_contribution(db: Session, group_id: str, subject_id: str, user_id: str, kind: str, description: str,
                     links: list[str] | None = None, hashes: list[str] | None = None, on: date | None = None) -> dict[str, Any]:
    c = _c.log_contribution(db, group_id, subject_id, user_id, kind, description, links, hashes, on)
    return {"id": c.id, "group_id": group_id, "subject_id": c.subject_id, "kind": kind}


def contributions_for(db: Session, subject_kind: str, subject_id: str) -> list[dict[str, Any]]:
    """Ledger entries for a subject (a project / paper id). `subject_kind` is informational ("paper", "project"...)."""
    rows = db.execute(select(LedgerContribution.group_id).where(LedgerContribution.subject_id == subject_id).distinct()).scalars()
    out: list[dict[str, Any]] = []
    for gid in rows:
        out += [{**e, "subject_kind": subject_kind} for e in _c.entries(db, gid, subject_id)]
    return out


def credit_statement(db: Session, group_id: str, subject_id: str) -> dict[str, Any]:
    return _credit.credit_statement(db, group_id, subject_id)


def authorship_order(db: Session, group_id: str) -> list[str]:
    from .agreements import authorship_order as f

    return f(db, group_id)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    mine = db.execute(select(LedgerContribution).where(LedgerContribution.user_id == user_id)).scalars().all()
    reviews = db.execute(select(LedgerReview).where(LedgerReview.user_id == user_id)).scalars().all()
    sigs = db.execute(select(LedgerSignature).where(LedgerSignature.user_id == user_id)).scalars().all()
    return {
        "contributions": [{"id": c.id, "group_id": c.group_id, "subject_id": c.subject_id, "kind": c.kind,
                           "description": c.description, "date": c.on.isoformat()} for c in mine],
        "reviews": [{"contribution_id": r.contribution_id, "verdict": r.verdict, "note": r.note} for r in reviews],
        "signatures": [{"version_id": s.version_id, "signed_at": s.signed_at.isoformat()} for s in sigs],
    }
