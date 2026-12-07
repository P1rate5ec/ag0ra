"""Functions other modules may call (escrow, fine-tuning labs, the co-op model)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import service
from .models import CleanReport

STATEMENT = service.STATEMENT


def check(db: Session, item_id: str, intended_use: dict | str, actor_id: str | None = None,
          deal_id: str | None = None) -> dict:
    """Walk the declared provenance of Title `item_id` and evaluate it for `intended_use`
    ("research" | "commercial" | "redistribution" or {purpose, field, on, derivative}). The report is stored and
    sealed. Returns {status: clean|warnings|conflicts, findings: [{code, severity, message, edge, upstream, depth}],
    upstream, report_id, seal_id, statement}. Raises LookupError if the title does not exist, ValueError on bad use.
    No access check: the caller checks the actor may see the item."""
    return service.to_dict(service.check(db, item_id, intended_use, actor_id, deal_id))


def get_report(db: Session, report_id: str) -> dict | None:
    row = db.get(CleanReport, report_id)
    return service.to_dict(row) if row else None


def reports_for_deal(db: Session, deal_id: str) -> list[dict]:
    return [service.to_dict(r) for r in db.execute(select(CleanReport).where(CleanReport.deal_id == deal_id)).scalars()]


def export_user_data(db: Session, user_id: str) -> dict:
    rows = db.execute(select(CleanReport).where(CleanReport.requested_by == user_id)).scalars()
    return {"statement": STATEMENT, "reports": [service.to_dict(r) for r in rows]}


def delete_user_data(db: Session, user_id: str) -> None:
    """Reports may be attached to deals other people rely on: keep them, drop the requester link."""
    for r in db.execute(select(CleanReport).where(CleanReport.requested_by == user_id)).scalars():
        r.requested_by = None
    db.flush()
