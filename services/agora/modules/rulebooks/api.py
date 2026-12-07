"""Functions other modules may call. A rulebook is an agreement between members, not law."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import service
from .models import MemberExit, Objection, Rulebook

STATEMENT = service.STATEMENT
TEMPLATES = service.TEMPLATES


def default_owners(db: Session, group_id: str, subject_id: str | None = None) -> dict | None:
    """Default owners for a new group title from the active rulebook, or None if the group has none.
    Returns {owners: [{user_id|None, name?, share_bps, basis}] (sum 10000), contributor_ids, rulebook_id, template,
    version, notice, notes, objection_until, statement}. Deterministic for the same ledger state."""
    return service.default_owners(db, group_id, subject_id)


def active_rulebook(db: Session, group_id: str) -> dict | None:
    rb = service.active(db, group_id)
    return service.to_dict(rb) if rb else None


def export_user_data(db: Session, user_id: str) -> dict:
    return {"statement": STATEMENT,
            "proposed": [service.to_dict(r) for r in db.execute(select(Rulebook).where(Rulebook.proposed_by == user_id)).scalars()],
            "objections": [{"id": o.id, "group_id": o.group_id, "title_id": o.title_id, "reason": o.reason,
                            "created_at": o.created_at.isoformat()}
                           for o in db.execute(select(Objection).where(Objection.user_id == user_id)).scalars()],
            "exits": [{"group_id": e.group_id, "rule": e.rule, "at": e.at.isoformat()}
                      for e in db.execute(select(MemberExit).where(MemberExit.user_id == user_id)).scalars()]}


def delete_user_data(db: Session, user_id: str) -> None:
    """Objections and exits are personal: delete. Rulebooks belong to the group: keep, anonymise the proposer."""
    for o in db.execute(select(Objection).where(Objection.user_id == user_id)).scalars():
        db.delete(o)
    for e in db.execute(select(MemberExit).where(MemberExit.user_id == user_id)).scalars():
        db.delete(e)
    for r in db.execute(select(Rulebook).where(Rulebook.proposed_by == user_id)).scalars():
        r.proposed_by = "(deleted account)"
    db.flush()
