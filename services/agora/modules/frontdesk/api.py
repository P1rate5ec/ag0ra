"""Functions other modules may call. Import lazily: `from agora.modules.frontdesk import api as frontdesk_api`."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from . import service as svc
from .models import Desk, DeskNote, DeskQuestion, DeskStaff


def _key(identifier: str) -> str | None:
    try:
        from agora.modules.integrations import api as integ
        parsed = integ.parse_identifier(identifier)
    except ImportError:
        return None
    if not parsed:
        return None
    kind, ident = parsed
    return f"arxiv:{ident.lower()}" if kind == "arxiv" else f"doi:{svc.clean_doi(ident)}"


def desk_for_paper(db: Session, identifier: str) -> dict[str, Any] | None:
    """Public summary of the live desk for a DOI / arXiv id / URL, or None. Used by paper rooms and search to link out."""
    key = _key(identifier)
    if not key:
        return None
    d = db.execute(select(Desk).where(Desk.paper_key == key, Desk.status == "active")).scalar_one_or_none()
    if d is None:
        return None
    return {"id": d.id, "slug": d.slug, "title": d.title, "path": f"/desk/{d.slug}", "verified_author": d.verified,
            "owner_name": svc._name(db, d.owner_id), "accepting_questions": True}


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    desks = list(db.execute(select(Desk).where(Desk.owner_id == user_id)).scalars())
    ids = [d.id for d in desks]
    notes = db.execute(select(DeskNote).where(DeskNote.created_by == user_id)).scalars()
    asked = db.execute(select(DeskQuestion).where(DeskQuestion.asker_id == user_id)).scalars()
    staff = db.execute(select(DeskStaff).where(DeskStaff.user_id == user_id)).scalars()
    return {
        "desks": [{"id": d.id, "paper": d.paper_key, "title": d.title, "status": d.status, "away": d.away} for d in desks],
        "notes": [svc.note_view(n) | {"desk_id": n.desk_id} for n in notes],
        "questions_asked": [{"desk_id": q.desk_id, "text": q.text, "status": q.status, "answer": q.answer} for q in asked],
        "staff_of": [s.desk_id for s in staff],
        "questions_on_my_desks": db.execute(select(DeskQuestion.id).where(DeskQuestion.desk_id.in_(ids))).scalars().all() if ids else [],
    }


def delete_user_data(db: Session, user_id: str) -> None:
    """Account deletion: remove the user's desks (with notes and questions); detach them elsewhere."""
    ids = list(db.execute(select(Desk.id).where(Desk.owner_id == user_id)).scalars())
    if ids:
        for model in (DeskNote, DeskQuestion, DeskStaff):
            db.execute(delete(model).where(model.desk_id.in_(ids)))
        db.execute(delete(Desk).where(Desk.id.in_(ids)))
    db.execute(delete(DeskStaff).where(DeskStaff.user_id == user_id))
    db.execute(update(DeskQuestion).where(DeskQuestion.asker_id == user_id).values(asker_id=None, token_hash=""))
    db.execute(update(DeskQuestion).where(DeskQuestion.answered_by_user == user_id).values(answered_by_user=None))
    db.execute(update(DeskNote).where(DeskNote.created_by == user_id).values(created_by="deleted"))
    db.flush()
