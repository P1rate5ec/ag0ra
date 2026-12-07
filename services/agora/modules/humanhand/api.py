"""Functions other modules may call. Evidence only: inventorship/authorship are legal or editorial decisions."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import exports, service
from .models import HHAIUse, HHEntry, HHRecord

STATEMENT = service.STATEMENT


def get_record(db: Session, record_id: str, viewer_id: str | None = None) -> dict | None:
    r = db.get(HHRecord, record_id)
    if r is None or (viewer_id is not None and not service.can_view(db, r, viewer_id)):
        return None
    return service.record_dict(db, r)


def records_for_item(db: Session, item_id: str) -> list[dict]:
    return [service.record_dict(db, r) for r in db.execute(select(HHRecord).where(HHRecord.item_id == item_id)).scalars()]


def journal_statement(db: Session, record_id: str) -> dict | None:
    r = db.get(HHRecord, record_id)
    return exports.journal_statement(db, r) if r else None


def export_user_data(db: Session, user_id: str) -> dict:
    own = db.execute(select(HHRecord).where(HHRecord.created_by == user_id)).scalars()
    mine = db.execute(select(HHEntry).where(HHEntry.user_id == user_id)).scalars()
    return {"statement": STATEMENT, "records": [service.record_dict(db, r) for r in own],
            "my_entries": [{**service.entry_dict(db, e), "record_id": e.record_id} for e in mine]}


def delete_user_data(db: Session, user_id: str) -> None:
    """Delete the person's draft records and their unsealed entries. Sealed records are evidence others rely on:
    the person's entries stay but are anonymised (user id replaced; the name shows as "(deleted account)")."""
    for r in db.execute(select(HHRecord).where(HHRecord.created_by == user_id, HHRecord.status == "draft")).scalars():
        for e in service.entries(db, r.id):
            db.delete(e)
        for a in service.ai_uses(db, r.id):
            db.delete(a)
        db.delete(r)
    db.flush()
    for e in db.execute(select(HHEntry).where(HHEntry.user_id == user_id)).scalars():
        r = db.get(HHRecord, e.record_id)
        if r is not None and r.status == "draft":
            db.delete(e)
        else:
            e.user_id = "(deleted account)"
    for e in db.execute(select(HHEntry).where(HHEntry.added_by == user_id)).scalars():
        e.added_by = "(deleted account)"
    for a in db.execute(select(HHAIUse).where(HHAIUse.added_by == user_id)).scalars():
        a.added_by = None
    for r in db.execute(select(HHRecord).where(HHRecord.created_by == user_id)).scalars():
        r.created_by = "(deleted account)"
    db.flush()
