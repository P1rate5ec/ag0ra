"""Functions other modules may call. See README.md."""
from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import service
from .models import Enrollment, Finding, Programme, RoomSession


def badge(db: Session, programme_id: str) -> dict | None:
    """Public counts only: {text, verified_testers, accepted_findings, ...}."""
    p = db.get(Programme, programme_id)
    return service.badge(db, p) if p else None


def hazard_reasons(text: str) -> list[str]:
    return service.hazard_reasons(text)


def export_user_data(db: Session, user_id: str) -> dict:
    fs = db.execute(select(Finding).where(Finding.tester_id == user_id)).scalars()
    ens = db.execute(select(Enrollment).where(Enrollment.tester_id == user_id)).scalars()
    progs = db.execute(select(Programme).where(Programme.created_by == user_id)).scalars()
    return {"findings": [service.finding_dict(f) for f in fs],
            "enrollments": [{"programme_id": e.programme_id, "status": e.status, "evidence": e.evidence} for e in ens],
            "programmes_created": [{"id": p.id, "title": p.title} for p in progs]}


def delete_user_data(db: Session, user_id: str) -> None:
    """Findings already accepted are the owner's record (body kept, tester anonymised); pending ones are erased."""
    for f in db.execute(select(Finding).where(Finding.tester_id == user_id)).scalars():
        if f.status != "accepted":
            f.body, f.status = "", "rejected"
        f.tester_id = "deleted"
    db.execute(update(Enrollment).where(Enrollment.tester_id == user_id).values(tester_id="deleted", evidence=[]))
    db.execute(update(RoomSession).where(RoomSession.tester_id == user_id).values(tester_id="deleted"))
    db.execute(update(Programme).where(Programme.created_by == user_id).values(created_by="deleted"))
