"""Open peer review: reviewer search, conflict-of-interest check, invitations, reviews, responses, revisions."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events, groups
from agora.core.errors import BadRequest, Conflict, NotFound
from agora.core.ids import utcnow
from agora.core.models import User
from agora.core.notify import notify

from . import clients, manuscripts
from .common import author_ids, canonical_sha, get_manuscript, require_author, require_group_member, seal
from .models import PubCoiLog, PubInvitation, PubManuscript, PubResponse, PubReview

RECOMMENDATIONS = ("accept", "minor", "major", "reject")
REVIEWABLE = ("preprint_posted", "under_review", "reviewed")


def _try(fn, default):
    try:
        return fn()
    except ImportError:
        return default


def conflict_reason(db: Session, person_id: str, author_user_ids: set[str], group_id: str | None = None) -> str | None:
    """Why `person_id` may not review/decide on work by these authors (None = no conflict found).
    Checks: is an author, member of the authors' group, connected to an author, shares a co-author key with any
    author (OpenAlex-derived `integrations.api.coauthor_keys`), or blocked either way."""
    if person_id in author_user_ids:
        return "is an author"
    if group_id and groups.is_member(db, group_id, person_id):
        return "member of the authors' group"
    for a in author_user_ids:
        if _try(lambda a=a: __import__("agora.modules.moderation.api", fromlist=["x"]).is_blocked(db, person_id, a), False):
            return "blocked relationship with an author"
    conns: set[str] = set()
    for a in author_user_ids:
        conns |= set(_try(lambda a=a: __import__("agora.modules.requests.api", fromlist=["x"]).connections_of(db, a), []))
    if person_id in conns:
        return "connected to an author"
    mine = _try(lambda: set(__import__("agora.modules.integrations.api", fromlist=["x"]).coauthor_keys(db, person_id)), set())
    if mine:
        for a in author_user_ids:
            theirs = _try(lambda a=a: set(__import__("agora.modules.integrations.api", fromlist=["x"]).coauthor_keys(db, a)), set())
            if mine & theirs:
                return "shares co-authors with an author"
    return None


def _log_coi(db: Session, ms_id: str | None, user_id: str, role: str, reason: str, journal_id: str | None = None) -> None:
    """Record a conflict. Written in its own short transaction so the record survives the request failing
    (a refused invitation rolls the request's transaction back)."""
    from agora.core.db import session_factory

    own = session_factory()()
    try:
        own.add(PubCoiLog(manuscript_id=ms_id, journal_id=journal_id, user_id=user_id, role=role, reason=reason[:300]))
        own.commit()
    finally:
        own.close()


def suggest_reviewers(db: Session, ms: PubManuscript, user_id: str, limit: int = 10) -> dict[str, Any]:
    require_group_member(db, ms, user_id)
    text = " ".join([ms.title, ms.abstract, *ms.keywords])
    authors = author_ids(db, ms.id)
    try:
        from agora.modules.matching import api as matching

        hits = matching.search_people(db, text, exclude_user_ids=authors, limit=limit * 4)
        author_fields: set[str] = set()
        for a in authors:
            author_fields |= set(matching.fields_of(db, a))
        field_of = lambda uid: set(matching.fields_of(db, uid))
    except ImportError:
        hits, author_fields, field_of = [], set(), lambda uid: set()
    cands, excluded = [], []
    for h in hits:
        uid = h["user_id"]
        reason = conflict_reason(db, uid, authors, ms.group_id)
        if reason:
            excluded.append({"user_id": uid, "reason": reason})
            _log_coi(db, ms.id, uid, "reviewer", reason)
            continue
        fields = field_of(uid)
        cands.append({"user_id": uid, "score": h.get("score"), "why": h.get("why"),
                      "other_field": bool(fields and author_fields and not (fields & author_fields))})
    return {"candidates": cands[:limit], "excluded": excluded}


def invite(db: Session, ms: PubManuscript, inviter_id: str, reviewer_id: str, due_days: int = 21, why: str = "") -> PubInvitation:
    require_group_member(db, ms, inviter_id)
    if ms.status not in REVIEWABLE:
        raise Conflict("post a preprint before inviting reviewers")
    u = db.get(User, reviewer_id)
    if u is None or u.is_agent or u.status != "active":
        raise BadRequest("reviewer must be an active human user")
    reason = conflict_reason(db, reviewer_id, author_ids(db, ms.id), ms.group_id)
    if reason:
        _log_coi(db, ms.id, reviewer_id, "reviewer", reason)
        raise Conflict(f"conflict of interest: {reason}")
    existing = db.execute(select(PubInvitation).where(
        PubInvitation.manuscript_id == ms.id, PubInvitation.reviewer_id == reviewer_id,
        PubInvitation.round == ms.round)).scalar_one_or_none()
    if existing:
        raise Conflict("already invited in this round")
    n = len(db.execute(select(PubInvitation.id).where(PubInvitation.manuscript_id == ms.id,
                                                      PubInvitation.round == ms.round)).all()) + 1
    inv = PubInvitation(manuscript_id=ms.id, reviewer_id=reviewer_id, invited_by=inviter_id, round=ms.round,
                        alias=f"Reviewer {n}", why=why[:500],
                        due_at=utcnow() + timedelta(days=max(1, min(due_days, 120))))
    db.add(inv)
    ms.status = "under_review"
    db.flush()
    notify(db, reviewer_id, "publishing.review_invitation", "Invitation to review a preprint",
           f"You were invited to review \"{ms.title[:120]}\". You can decline without giving a reason.",
           {"invitation_id": inv.id, "manuscript_id": ms.id})
    return inv


def respond(db: Session, inv_id: str, user_id: str, accept: bool, anonymous: bool = False) -> PubInvitation:
    """The reviewer decides on accepting whether to review anonymously (can only get more anonymous later)."""
    inv = db.get(PubInvitation, inv_id)
    if inv is None or inv.reviewer_id != user_id:
        raise NotFound("invitation not found")
    if inv.status != "invited":
        raise Conflict(f"invitation is {inv.status}")
    inv.status = "accepted" if accept else "declined"
    inv.anonymous = bool(anonymous) and accept
    db.flush()
    return inv


def send_reminders(db: Session, now: datetime | None = None, lead_days: int = 3, max_reminders: int = 3) -> int:
    """For a scheduler: remind accepted reviewers whose review is due within `lead_days` or overdue."""
    now = now or utcnow()
    sent = 0
    for inv in db.execute(select(PubInvitation).where(PubInvitation.status.in_(("invited", "accepted")))).scalars():
        due = inv.due_at
        if due is not None and due.tzinfo is None:
            due = due.replace(tzinfo=now.tzinfo)
        if due is None or inv.reminders >= max_reminders or due - now > timedelta(days=lead_days):
            continue
        inv.reminders += 1
        sent += 1
        notify(db, inv.reviewer_id, "publishing.review_reminder", "Review reminder",
               "A review you were invited to is due soon or overdue.", {"invitation_id": inv.id})
    db.flush()
    return sent


def submit(db: Session, inv_id: str, user_id: str, recommendation: str, summary: str = "", strengths: str = "",
           weaknesses: str = "", comments: str = "", signed: bool = True, orcid_credit: bool = False) -> PubReview:
    inv = db.get(PubInvitation, inv_id)
    if inv is None or inv.reviewer_id != user_id:
        raise NotFound("invitation not found")
    if inv.status != "accepted":
        raise Conflict("accept the invitation first" if inv.status == "invited" else f"invitation is {inv.status}")
    if recommendation not in RECOMMENDATIONS:
        raise BadRequest(f"recommendation must be one of {', '.join(RECOMMENDATIONS)}")
    if not (summary.strip() or comments.strip()):
        raise BadRequest("a review needs a summary or comments")
    ms = get_manuscript(db, inv.manuscript_id)
    signed = bool(signed) and not inv.anonymous  # chosen anonymity can only be kept, never undone
    inv.anonymous = not signed
    r = PubReview(invitation_id=inv.id, manuscript_id=ms.id, reviewer_id=user_id, round=inv.round, summary=summary,
                  strengths=strengths, weaknesses=weaknesses, comments=comments, recommendation=recommendation,
                  signed=signed, orcid_credit=orcid_credit)
    db.add(r)
    inv.status = "submitted"
    db.flush()
    body = {"manuscript_id": ms.id, "round": inv.round, "recommendation": recommendation, "summary": summary,
            "strengths": strengths, "weaknesses": weaknesses, "comments": comments}
    r.seal_id = seal(db, user_id, canonical_sha(body), "peer_review", {"manuscript_id": ms.id, "review_id": r.id})
    reviewer = db.get(User, user_id)
    md: dict[str, Any] = {"title": f"Review of: {ms.title}"[:300], "url": f"https://agora.local/reviews/{r.id}",
                          "date": utcnow().date().isoformat(), "reviewed_doi": ms.doi or "", "signed": signed,
                          "recommendation": recommendation,
                          "authors": [{"name": reviewer.display_name, "orcid": reviewer.orcid}] if signed and reviewer else []}
    r.doi = clients.get_doi().register("review", md)["doi"]
    if orcid_credit and reviewer and reviewer.orcid:
        clients.get_orcid().add_peer_review(reviewer.orcid, {"doi": r.doi, "reviewed_doi": ms.doi,
                                                             "role": "reviewer", "anonymous": not signed})
    for uid in author_ids(db, ms.id):  # deliberately no reviewer identity in the notification
        notify(db, uid, "publishing.review_submitted", "A review was submitted", f"New review on \"{ms.title[:120]}\".",
               {"manuscript_id": ms.id, "review_id": r.id})
    events.publish(db, "publishing.review_submitted", {"manuscript_id": ms.id, "review_id": r.id, "doi": r.doi,
                                                       "group_id": ms.group_id})
    return r


def _can_see_reviews(db: Session, ms: PubManuscript, viewer_id: str) -> bool:
    if groups.is_member(db, ms.group_id, viewer_id):
        return True
    return db.execute(select(PubInvitation.id).where(PubInvitation.manuscript_id == ms.id,
                                                     PubInvitation.reviewer_id == viewer_id)).first() is not None


def review_view(db: Session, r: PubReview, viewer_id: str) -> dict[str, Any]:
    """Anonymous reviewer ids are visible only to the reviewer themselves, in every route."""
    mine = r.reviewer_id == viewer_id
    out: dict[str, Any] = {
        "id": r.id, "manuscript_id": r.manuscript_id, "round": r.round, "recommendation": r.recommendation,
        "summary": r.summary, "strengths": r.strengths, "weaknesses": r.weaknesses, "comments": r.comments,
        "signed": r.signed, "doi": r.doi, "seal_id": r.seal_id, "mine": mine,
        "responses": [{"id": x.id, "author_id": x.author_id, "text": x.text, "created_at": x.created_at.isoformat()}
                      for x in db.execute(select(PubResponse).where(PubResponse.review_id == r.id)).scalars()],
    }
    if r.signed or mine:
        out["reviewer_id"] = r.reviewer_id
        out["reviewer_name"] = (db.get(User, r.reviewer_id).display_name if db.get(User, r.reviewer_id) else "")
    else:
        inv = db.get(PubInvitation, r.invitation_id)
        out["reviewer_alias"] = inv.alias if inv else "Reviewer"
    return out


def list_reviews(db: Session, ms: PubManuscript, viewer_id: str) -> list[dict[str, Any]]:
    if not _can_see_reviews(db, ms, viewer_id):
        raise NotFound("manuscript not found")
    rows = db.execute(select(PubReview).where(PubReview.manuscript_id == ms.id).order_by(PubReview.created_at)).scalars()
    return [review_view(db, r, viewer_id) for r in rows]


def _ms_title(db: Session, ms_id: str) -> str:
    ms = db.get(PubManuscript, ms_id)
    return ms.title if ms is not None else ""


def invitation_view(db: Session, inv: PubInvitation, viewer_id: str) -> dict[str, Any]:
    out = {"id": inv.id, "manuscript_id": inv.manuscript_id, "round": inv.round, "status": inv.status,
           "anonymous": inv.anonymous, "alias": inv.alias, "due_at": inv.due_at.isoformat() if inv.due_at else None,
           "reminders": inv.reminders, "manuscript_title": _ms_title(db, inv.manuscript_id)}
    if inv.reviewer_id == viewer_id or (inv.status == "submitted" and not inv.anonymous):
        out["reviewer_id"] = inv.reviewer_id
    return out


def list_invitations(db: Session, ms: PubManuscript, viewer_id: str) -> list[dict[str, Any]]:
    require_group_member(db, ms, viewer_id)
    rows = db.execute(select(PubInvitation).where(PubInvitation.manuscript_id == ms.id)).scalars()
    return [invitation_view(db, i, viewer_id) for i in rows]


def respond_to_review(db: Session, review_id: str, user_id: str, text: str) -> PubResponse:
    r = db.get(PubReview, review_id)
    if r is None:
        raise NotFound("review not found")
    ms = get_manuscript(db, r.manuscript_id)
    require_group_member(db, ms, user_id)
    require_author(db, ms, user_id)
    if not text.strip():
        raise BadRequest("response text required")
    resp = PubResponse(review_id=r.id, manuscript_id=ms.id, author_id=user_id, text=text[:10000])
    db.add(resp)
    db.flush()
    return resp


def close_round(db: Session, ms: PubManuscript, user_id: str) -> PubManuscript:
    require_group_member(db, ms, user_id)
    if ms.status != "under_review":
        raise Conflict(f"manuscript is {ms.status}")
    n = db.execute(select(PubReview.id).where(PubReview.manuscript_id == ms.id, PubReview.round == ms.round)).first()
    if n is None:
        raise BadRequest("no submitted review in this round")
    ms.status = "reviewed"
    db.flush()
    return ms


def start_revision(db: Session, ms: PubManuscript, user_id: str, content: str, note: str = "") -> PubManuscript:
    """Author revises after a round: new version, round + 1, previous (non-declined) reviewers re-invited."""
    require_group_member(db, ms, user_id)
    if ms.status != "reviewed":
        raise Conflict("close the review round first")
    manuscripts.add_version(db, ms.id, user_id, content, note or f"revision after round {ms.round}")
    prev = list(db.execute(select(PubInvitation).where(PubInvitation.manuscript_id == ms.id,
                                                       PubInvitation.round == ms.round,
                                                       PubInvitation.status != "declined")).scalars())
    ms.round += 1
    ms.status = "under_review"
    db.flush()
    for p in prev:
        db.add(PubInvitation(manuscript_id=ms.id, reviewer_id=p.reviewer_id, invited_by=user_id, round=ms.round,
                             anonymous=p.anonymous, alias=p.alias, due_at=utcnow() + timedelta(days=21)))
        notify(db, p.reviewer_id, "publishing.review_invitation", "Revised preprint to review",
               f"A revision of \"{ms.title[:120]}\" is ready.", {"manuscript_id": ms.id})
    db.flush()
    return ms


