"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import badges, manuscripts
from .common import authors_of
from .models import PubAuthor, PubInvitation, PubManuscript, PubResponse, PubReview


def manuscript_status(db: Session, manuscript_id: str) -> dict[str, Any]:
    """Public-safe status summary ({} when unknown): status, doi, round, author confirmations, review count, badges."""
    ms = db.get(PubManuscript, manuscript_id)
    if ms is None:
        return {}
    authors = authors_of(db, ms.id)
    n_reviews = len(db.execute(select(PubReview.id).where(PubReview.manuscript_id == ms.id)).all())
    return {"manuscript_id": ms.id, "group_id": ms.group_id, "title": ms.title, "status": ms.status, "doi": ms.doi,
            "round": ms.round, "authors": len(authors), "authors_confirmed": sum(1 for a in authors if a.confirmed_at),
            "reviews": n_reviews, "badges": [b["kind"] for b in badges.current(db, ms)]}


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    ids = set(db.execute(select(PubAuthor.manuscript_id).where(PubAuthor.user_id == user_id)).scalars())
    ids |= set(db.execute(select(PubManuscript.id).where(PubManuscript.created_by == user_id)).scalars())
    mss = [manuscripts.manuscript_view(db, m) for m in db.execute(select(PubManuscript).where(PubManuscript.id.in_(ids))).scalars()] if ids else []
    revs = db.execute(select(PubReview).where(PubReview.reviewer_id == user_id)).scalars().all()
    invs = db.execute(select(PubInvitation).where(PubInvitation.reviewer_id == user_id)).scalars().all()
    resps = db.execute(select(PubResponse).where(or_(PubResponse.author_id == user_id))).scalars().all()
    return {
        "manuscripts": mss,
        "reviews_written": [{"id": r.id, "manuscript_id": r.manuscript_id, "recommendation": r.recommendation,
                             "signed": r.signed, "doi": r.doi, "summary": r.summary, "comments": r.comments} for r in revs],
        "invitations": [{"id": i.id, "manuscript_id": i.manuscript_id, "status": i.status, "anonymous": i.anonymous} for i in invs],
        "author_responses": [{"review_id": x.review_id, "text": x.text} for x in resps],
    }


def manuscript_facts(db: Session, manuscript_id: str) -> dict[str, Any]:
    """Facts for a group's own story (used by makingof): ledger subject, versions with seal ids and times, review events.
    No reviewer identities. {} when unknown. Callers must have checked the caller's group membership."""
    from .common import seal_time
    from .models import PubVersion

    ms = db.get(PubManuscript, manuscript_id)
    if ms is None:
        return {}
    vs = db.execute(select(PubVersion).where(PubVersion.manuscript_id == ms.id).order_by(PubVersion.number)).scalars()
    revs = db.execute(select(PubReview).where(PubReview.manuscript_id == ms.id).order_by(PubReview.created_at)).scalars()
    return {
        "manuscript_id": ms.id, "group_id": ms.group_id, "title": ms.title, "status": ms.status, "doi": ms.doi,
        "ledger_subject_id": ms.ledger_subject_id or ms.id,
        "author_ids": [a.user_id for a in authors_of(db, ms.id)],
        "versions": [{"id": v.id, "number": v.number, "sha256": v.sha256, "at": v.created_at.isoformat(), "note": v.note,
                      "seal_id": v.seal_id, "seal_at": seal_time(db, v.seal_id), "doi": v.doi} for v in vs],
        "reviews": [{"id": r.id, "round": r.round, "recommendation": r.recommendation, "at": r.created_at.isoformat()}
                    for r in revs],
    }


def create_manuscript_shell(db: Session, user_id: str, title: str, *, group_id: str | None, authors: list[dict[str, Any]],
                            source_kind: str, source_id: str, abstract: str = "") -> dict[str, Any] | None:
    """A draft manuscript seeded from another module's finished work (e.g. a released Many Hands study).

    It lives in `group_id` (the caller's group; `user_id` must be a member) with `ledger_subject_id = source_id`, so
    the ledger credit logged for that work drives `sync_authors` later. `authors` is the proposed order
    ([{user_id, ...}]); members of the group become author rows now, the others are listed in the first draft for
    the group to invite (manuscript authors must be group members). Returns {id, group_id, authors_added,
    authors_pending} or None when there is no group to put it in."""
    from agora.core.models import User

    if not group_id:
        return None
    ms = manuscripts.create(db, user_id, group_id, title or "Untitled", abstract=abstract, ledger_subject_id=source_id)
    from agora.core import groups as core_groups

    added: list[str] = []
    pending: list[str] = []
    lines = [f"# {ms.title}", "", f"Draft created from {source_kind} {source_id}.", "", "## Proposed authors (in order)"]
    for a in authors:
        uid = a.get("user_id")
        u = db.get(User, uid) if uid else None
        if u is None or u.is_agent:
            continue
        member = core_groups.is_member(db, group_id, u.id)
        lines.append(f"- {u.display_name or 'Unknown'}{' (' + a['lab'] + ')' if a.get('lab') else ''}"
                     f"{'' if member else ' (not yet in this group)'}")
        if member and u.id not in added:
            db.add(PubAuthor(manuscript_id=ms.id, user_id=u.id, name=(u.display_name or "Unknown")[:200], position=len(added),
                             roles=[], source="manual"))
            added.append(u.id)
        elif not member:
            pending.append(u.id)
    db.flush()
    manuscripts.add_version(db, ms.id, user_id, "\n".join(lines), f"created from {source_kind}")
    return {"id": ms.id, "group_id": group_id, "authors_added": added, "authors_pending": pending}
