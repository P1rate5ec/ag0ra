"""Desk creation, staff, notes, public view. Asking lives in asking.py, the author queue in queue.py."""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agora.core import embeddings
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.models import User

from .models import Desk, DeskNote, DeskQuestion, DeskStaff

MAX_NOTES = 200
NOTE_KINDS = ("protocol", "reagent", "instrument", "parameter", "pitfall", "code_data", "faq", "other")
AI_LABEL = "AI answer from this paper's front desk. It is not the author and can be wrong."


def clean_doi(doi: str) -> str:
    return doi.strip().lower().removeprefix("https://doi.org/").removeprefix("doi:")


def paper_key_and_slug(paper: dict[str, Any]) -> tuple[str, str]:
    if paper.get("arxiv_id") and not paper.get("doi"):
        key = f"arxiv:{str(paper['arxiv_id']).lower()}"
    elif paper.get("doi"):
        key = f"doi:{clean_doi(str(paper['doi']))}"
    else:
        raise BadRequest("paper has no DOI or arXiv id")
    slug = re.sub(r"[^a-z0-9]+", "-", key.replace(":", "-")).strip("-")[:200]
    return key, slug


def _name(db: Session, user_id: str) -> str:
    u = db.get(User, user_id)
    return (u.display_name if u else "") or "the author"


def check(text: str, what: str) -> None:
    try:
        from agora.modules.moderation import api as mod
        ok, _ = mod.check_text(text)
    except ImportError:
        return
    if not ok:
        raise BadRequest(f"{what} was not accepted by the content filter")


def verify_authorship(db: Session, user_id: str, paper: dict[str, Any]) -> str:
    """Return "works" | "orcid" | "" (unverified)."""
    doi = clean_doi(paper.get("doi") or "")
    try:
        from agora.modules.integrations import api as integ
        mine = {clean_doi(w.get("doi") or "") for w in integ.works_for(db, user_id)}
        if doi and doi in mine:
            return "works"
    except ImportError:
        pass
    u = db.get(User, user_id)
    orcid = (u.orcid or "").strip().lower().rsplit("/", 1)[-1] if u else ""
    if orcid:
        for a in paper.get("authors") or []:
            blob = (a.get("orcid") or "") if isinstance(a, dict) else str(a)
            if orcid in blob.lower():
                return "orcid"
    return ""


def create_desk(db: Session, user_id: str, identifier: str) -> Desk:
    from agora.modules.integrations import api as integ
    paper = integ.resolve_paper(identifier)
    if not paper or not paper.get("title"):
        raise BadRequest("could not resolve that paper; check the DOI or arXiv id")
    key, slug = paper_key_and_slug(paper)
    if db.execute(select(Desk).where(Desk.paper_key == key)).scalar_one_or_none():
        raise Conflict("this paper already has a desk")
    method = verify_authorship(db, user_id, paper)
    abstract = (paper.get("abstract") or "")[:6000]
    desk = Desk(
        paper_key=key, slug=slug, title=paper["title"][:600], abstract=abstract, authors=paper.get("authors") or [],
        year=paper.get("year"), doi=paper.get("doi"), arxiv_id=paper.get("arxiv_id"), url=paper.get("url"),
        owner_id=user_id, verified=bool(method), verification_method=method,
        status="active" if method else "pending_verification",
        abstract_embedding=embeddings.embed_one(f"{paper['title']}. {abstract}"),
    )
    db.add(desk)
    db.flush()
    return desk


def get_desk(db: Session, desk_id: str) -> Desk:
    d = db.get(Desk, desk_id)
    if d is None:
        raise NotFound("desk not found")
    return d


def is_staff(db: Session, desk: Desk, user_id: str) -> bool:
    if desk.owner_id == user_id:
        return True
    return db.execute(select(DeskStaff).where(DeskStaff.desk_id == desk.id, DeskStaff.user_id == user_id)).first() is not None


def manage(db: Session, desk_id: str, user_id: str, owner_only: bool = False) -> Desk:
    """The desk, if the user runs it. 404 (not 403) for strangers so desks cannot be probed."""
    desk = get_desk(db, desk_id)
    if not is_staff(db, desk, user_id):
        raise NotFound("desk not found")
    if owner_only and desk.owner_id != user_id:
        raise Forbidden("only the desk owner can do this")
    return desk


def desk_view(db: Session, d: Desk) -> dict[str, Any]:
    staff = [s.user_id for s in db.execute(select(DeskStaff).where(DeskStaff.desk_id == d.id)).scalars()]
    return {**public_head(db, d), "id": d.id, "owner_id": d.owner_id, "staff": staff, "away": d.away,
            "away_message": d.away_message, "digest": d.digest, "report_count": d.report_count,
            "verification_method": d.verification_method}


def public_head(db: Session, d: Desk) -> dict[str, Any]:
    return {
        "slug": d.slug, "title": d.title, "authors": d.authors, "year": d.year, "doi": d.doi, "arxiv_id": d.arxiv_id,
        "url": d.url, "status": d.status, "verified_author": d.verified,
        "desk_owner": {"display_name": _name(db, d.owner_id), "verified": d.verified},
        "ai_label": AI_LABEL, "accepting_questions": d.status == "active", "away": d.away,
        "away_message": d.away_message if d.away else "",
    }


def update_settings(db: Session, d: Desk, away: bool | None, away_message: str | None, digest: str | None) -> Desk:
    if digest is not None:
        if digest not in ("instant", "daily"):
            raise BadRequest("digest must be instant or daily")
        d.digest = digest
    if away_message is not None:
        check(away_message, "away message")
        d.away_message = away_message[:500]
    if away is not None:
        d.away = away
    db.flush()
    if away is False:
        from .queue import flush_digest
        flush_digest(db, d)
    return d


def add_staff(db: Session, d: Desk, user_id: str) -> None:
    if db.get(User, user_id) is None:
        raise NotFound("user not found")
    if not is_staff(db, d, user_id):
        db.add(DeskStaff(desk_id=d.id, user_id=user_id))
        db.flush()


def remove_staff(db: Session, d: Desk, user_id: str) -> None:
    for s in db.execute(select(DeskStaff).where(DeskStaff.desk_id == d.id, DeskStaff.user_id == user_id)).scalars():
        db.delete(s)
    db.flush()


# ------------------------------------------------------------------ notes
def note_view(n: DeskNote) -> dict[str, Any]:
    return {"id": n.id, "title": n.title, "body": n.body, "kind": n.kind, "quotable": n.quotable,
            "source_question_id": n.source_question_id, "created_at": n.created_at.isoformat() if n.created_at else None}


def add_note(db: Session, d: Desk, user_id: str, title: str, body: str, kind: str = "other", quotable: bool = False,
             source_question_id: str | None = None) -> DeskNote:
    if kind not in NOTE_KINDS:
        raise BadRequest(f"kind must be one of {', '.join(NOTE_KINDS)}")
    if not title.strip() or not body.strip():
        raise BadRequest("a note needs a title and a body")
    check(f"{title}\n{body}", "note")
    count = db.execute(select(func.count()).select_from(DeskNote).where(DeskNote.desk_id == d.id)).scalar_one()
    if count >= MAX_NOTES:
        raise BadRequest(f"a desk holds at most {MAX_NOTES} notes")
    n = DeskNote(desk_id=d.id, title=title.strip()[:200], body=body.strip()[:8000], kind=kind, quotable=quotable,
                 created_by=user_id, source_question_id=source_question_id,
                 embedding=embeddings.embed_one(f"{title}\n{body}"))
    db.add(n)
    db.flush()
    return n


def edit_note(db: Session, d: Desk, note_id: str, **fields: Any) -> DeskNote:
    n = db.get(DeskNote, note_id)
    if n is None or n.desk_id != d.id:
        raise NotFound("note not found")
    for k in ("title", "body", "kind", "quotable"):
        if fields.get(k) is not None:
            setattr(n, k, fields[k])
    if n.kind not in NOTE_KINDS:
        raise BadRequest(f"kind must be one of {', '.join(NOTE_KINDS)}")
    check(f"{n.title}\n{n.body}", "note")
    n.embedding = embeddings.embed_one(f"{n.title}\n{n.body}")
    db.flush()
    return n


def delete_note(db: Session, d: Desk, note_id: str) -> None:
    n = db.get(DeskNote, note_id)
    if n is None or n.desk_id != d.id:
        raise NotFound("note not found")
    db.delete(n)
    db.flush()


# ------------------------------------------------------------------ public page
def public_page(db: Session, slug: str) -> dict[str, Any] | None:
    d = db.execute(select(Desk).where(Desk.slug == slug, Desk.status == "active")).scalar_one_or_none()
    if d is None:
        return None
    top = db.execute(
        select(DeskQuestion).where(DeskQuestion.desk_id == d.id, DeskQuestion.published.is_(True),
                                   DeskQuestion.status.in_(("answered", "resolved")))
        .order_by(DeskQuestion.ask_count.desc(), DeskQuestion.created_at.desc()).limit(10)
    ).scalars().all()
    return {
        **public_head(db, d), "abstract": d.abstract,
        "note_count": db.execute(select(func.count()).select_from(DeskNote).where(DeskNote.desk_id == d.id)).scalar_one(),
        "top_questions": [{"id": q.id, "question": q.text, "answer": q.answer, "answered_by": q.answered_by,
                           "asked": q.ask_count, "label": AI_LABEL if q.answered_by == "desk" else "Answered by the author"}
                          for q in top],
        "join": {"message": "Ask this paper's desk anything, or claim your own papers: join Agora.", "path": "/join"},
    }
