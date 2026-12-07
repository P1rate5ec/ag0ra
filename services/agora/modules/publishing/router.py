"""Publishing routes. Group members only for manuscripts; reviewers see only what their invitation allows."""
from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_admin, require_human, require_member_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import badges, integrity, journals, manuscripts, review
from .common import get_manuscript, require_group_member
from .models import PubInvitation, PubJournal, PubManuscript, PubSubmission

router = APIRouter(prefix="/publishing", tags=["publishing"])


def _journals_on() -> None:
    if os.environ.get("AGORA_FLAG_JOURNALS", "0") != "1":
        raise HTTPException(status_code=404, detail="feature not enabled")


class ManuscriptIn(BaseModel):
    group_id: str
    title: str
    abstract: str = ""
    format: str = "markdown"
    keywords: list[str] = []
    license: str = "CC-BY-4.0"
    funding: list[str] = []
    references: list[str] = []
    content: str = ""
    ledger_subject_id: str | None = None


class MetaIn(BaseModel):
    title: str | None = None
    abstract: str | None = None
    keywords: list[str] | None = None
    license: str | None = None
    funding: list[str] | None = None
    references: list[str] | None = None


class VersionIn(BaseModel):
    content: str
    note: str = ""


class AuthorsIn(BaseModel):
    manual: list[dict[str, Any]] | None = None


class ConfirmIn(BaseModel):
    orcid_consent: bool = False


class PreprintIn(BaseModel):
    target: str = "zenodo"
    version_id: str | None = None
    post_to_feed: bool = True


class ExternalIn(BaseModel):
    identifier: str


class InviteIn(BaseModel):
    reviewer_id: str
    due_days: int = 21
    why: str = ""


class RespondIn(BaseModel):
    accept: bool
    anonymous: bool = False


class ReviewIn(BaseModel):
    recommendation: str
    summary: str = Field(default="", max_length=20000)
    strengths: str = Field(default="", max_length=20000)
    weaknesses: str = Field(default="", max_length=20000)
    comments: str = Field(default="", max_length=20000)
    signed: bool = True
    orcid_credit: bool = False


class TextIn(BaseModel):
    text: str


class OpenIn(BaseModel):
    kind: str
    url: str
    sha256: str = ""
    ip_record_id: str | None = None


@router.post("/manuscripts", status_code=201)
def create(body: ManuscriptIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    ms = manuscripts.create(db, p.user_id, body.group_id, body.title, body.abstract, body.format, body.keywords,
                            body.license, body.funding, body.references, body.content, body.ledger_subject_id)
    return manuscripts.manuscript_view(db, ms)


@router.get("/manuscripts")
def list_mine(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    groups.require_member(db, group_id, p.user_id)
    rows = db.execute(select(PubManuscript).where(PubManuscript.group_id == group_id)).scalars()
    return [manuscripts.manuscript_view(db, m) for m in rows]


@router.get("/invitations/mine")
def my_invitations(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.execute(select(PubInvitation).where(PubInvitation.reviewer_id == p.user_id)).scalars()
    return [review.invitation_view(db, i, p.user_id) for i in rows]


@router.post("/invitations/{inv_id}/respond")
def respond(inv_id: str, body: RespondIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    return review.invitation_view(db, review.respond(db, inv_id, p.user_id, body.accept, body.anonymous), p.user_id)


@router.post("/invitations/{inv_id}/review", status_code=201)
def submit_review(inv_id: str, body: ReviewIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    r = review.submit(db, inv_id, p.user_id, body.recommendation, body.summary, body.strengths, body.weaknesses,
                      body.comments, body.signed, body.orcid_credit)
    return review.review_view(db, r, p.user_id)


@router.get("/invitations/{inv_id}/manuscript")
def review_copy(inv_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    inv = db.get(PubInvitation, inv_id)
    if inv is None or inv.reviewer_id != p.user_id or inv.status not in ("accepted", "submitted"):
        raise NotFound("invitation not found")
    ms = get_manuscript(db, inv.manuscript_id)
    v = manuscripts.latest_version(db, ms.id)
    return {"title": ms.title, "abstract": ms.abstract, "format": ms.fmt, "doi": ms.doi, "round": ms.round,
            "content": v.content if v else ""}


@router.post("/reviews/{review_id}/responses", status_code=201)
def respond_review(review_id: str, body: TextIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    r = review.respond_to_review(db, review_id, p.user_id, body.text)
    return {"id": r.id, "review_id": r.review_id, "text": r.text}


def _ms(db: Session, ms_id: str, user_id: str) -> PubManuscript:
    ms = get_manuscript(db, ms_id)
    require_group_member(db, ms, user_id)
    return ms


@router.get("/manuscripts/{ms_id}")
def get_one(ms_id: str, content: bool = False, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return manuscripts.manuscript_view(db, _ms(db, ms_id, p.user_id), with_content=content)


@router.patch("/manuscripts/{ms_id}")
def patch(ms_id: str, body: MetaIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    ms = manuscripts.update_meta(db, get_manuscript(db, ms_id), p.user_id, **body.model_dump())
    return manuscripts.manuscript_view(db, ms)


@router.post("/manuscripts/{ms_id}/versions", status_code=201)
def add_version(ms_id: str, body: VersionIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    v = manuscripts.add_version(db, ms_id, p.user_id, body.content, body.note)
    return {"id": v.id, "number": v.number, "sha256": v.sha256}


@router.post("/manuscripts/{ms_id}/authors/sync")
def sync_authors(ms_id: str, body: AuthorsIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    manuscripts.sync_authors(db, get_manuscript(db, ms_id), p.user_id, body.manual)
    return manuscripts.manuscript_view(db, get_manuscript(db, ms_id))["authors"]


@router.post("/manuscripts/{ms_id}/authors/confirm")
def confirm(ms_id: str, body: ConfirmIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    ms = _ms(db, ms_id, p.user_id)
    a = manuscripts.confirm_authorship(db, ms, p.user_id, body.orcid_consent)
    return {"user_id": a.user_id, "confirmed_at": a.confirmed_at.isoformat() if a.confirmed_at else None}


@router.post("/manuscripts/{ms_id}/ready")
def ready(ms_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return manuscripts.manuscript_view(db, manuscripts.mark_ready(db, get_manuscript(db, ms_id), p.user_id))


@router.post("/manuscripts/{ms_id}/preprint", status_code=201)
def preprint(ms_id: str, body: PreprintIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return manuscripts.post_preprint(db, get_manuscript(db, ms_id), p.user_id, body.target, body.version_id,
                                     body.post_to_feed)


@router.post("/manuscripts/{ms_id}/deposits/{dep_id}/confirm")
def confirm_external(ms_id: str, dep_id: str, body: ExternalIn, p: Principal = Depends(require_human),
                     db: Session = Depends(get_db)):
    return manuscripts.confirm_external_submission(db, get_manuscript(db, ms_id), dep_id, p.user_id, body.identifier)


@router.get("/manuscripts/{ms_id}/reviewers/suggest")
def suggest(ms_id: str, limit: int = 10, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return review.suggest_reviewers(db, get_manuscript(db, ms_id), p.user_id, min(max(limit, 1), 30))


@router.post("/manuscripts/{ms_id}/invitations", status_code=201)
def invite(ms_id: str, body: InviteIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    inv = review.invite(db, get_manuscript(db, ms_id), p.user_id, body.reviewer_id, body.due_days, body.why)
    return review.invitation_view(db, inv, p.user_id)


@router.get("/manuscripts/{ms_id}/invitations")
def invitations(ms_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return review.list_invitations(db, get_manuscript(db, ms_id), p.user_id)


@router.get("/manuscripts/{ms_id}/reviews")
def reviews(ms_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return review.list_reviews(db, get_manuscript(db, ms_id), p.user_id)


@router.post("/manuscripts/{ms_id}/close-round")
def close_round(ms_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return manuscripts.manuscript_view(db, review.close_round(db, get_manuscript(db, ms_id), p.user_id))


@router.post("/manuscripts/{ms_id}/revision", status_code=201)
def revision(ms_id: str, body: VersionIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return manuscripts.manuscript_view(db, review.start_revision(db, get_manuscript(db, ms_id), p.user_id,
                                                                 body.content, body.note))


@router.get("/manuscripts/{ms_id}/badges")
def get_badges(ms_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return badges.refresh(db, _ms(db, ms_id, p.user_id))


@router.post("/manuscripts/{ms_id}/figures", status_code=201)
async def upload_figure(ms_id: str, file: UploadFile = File(...), p: Principal = Depends(require_human),
                        db: Session = Depends(get_db)):
    """Register a figure image for duplicate detection (hashes only are stored)."""
    ms = _ms(db, ms_id, p.user_id)
    f = integrity.add_figure(db, ms, p.user_id, file.filename or "figure", await file.read(integrity.MAX_FIGURE_BYTES + 1))
    return {"id": f.id, "filename": f.filename, "phash": f.phash, "width": f.width, "height": f.height}


@router.get("/manuscripts/{ms_id}/integrity")
def integrity_report(ms_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Local screening report for the latest version: text overlap, duplicate figures, reference checks."""
    ms = _ms(db, ms_id, p.user_id)
    v = manuscripts.latest_version(db, ms.id)
    if v is None:
        raise HTTPException(status_code=409, detail="no version to screen")
    return integrity.screen(db, ms, v)


@router.post("/manuscripts/{ms_id}/badges/open", status_code=201)
def claim_badge(ms_id: str, body: OpenIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    b = badges.claim_open(db, get_manuscript(db, ms_id), p.user_id, body.kind, body.url, body.sha256, body.ip_record_id)
    return {"kind": b.kind, "evidence": b.evidence, "seal_id": b.seal_id}


# ---- overlay journals (flagged) ----

class JournalIn(BaseModel):
    name: str
    field: str
    policies: dict[str, str] = {}


class BoardIn(BaseModel):
    user_id: str
    role: str


class ActivateIn(BaseModel):
    issn: str | None = None


class SelectIn(BaseModel):
    manuscript_id: str


class DecisionIn(BaseModel):
    decision: str
    reasoning: str


def _journal(db: Session, journal_id: str) -> PubJournal:
    _journals_on()
    return journals.get_journal(db, journal_id)


@router.post("/journals", status_code=201)
def create_journal(body: JournalIn, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    _journals_on()
    return journals.journal_view(db, journals.create_journal(db, p.user_id, body.name, body.field, body.policies))


@router.get("/journals/{jid}")
def get_journal(jid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return journals.journal_view(db, _journal(db, jid))


@router.post("/journals/{jid}/board", status_code=201)
def add_board(jid: str, body: BoardIn, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    journals.add_board_member(db, _journal(db, jid), body.user_id, body.role)
    return journals.journal_view(db, _journal(db, jid))


@router.post("/journals/{jid}/activate")
def activate(jid: str, body: ActivateIn, p: Principal = Depends(require_admin), db: Session = Depends(get_db)):
    return journals.journal_view(db, journals.activate(db, _journal(db, jid), body.issn))


@router.post("/journals/{jid}/submissions", status_code=201)
def select_for_journal(jid: str, body: SelectIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return journals.submission_view(db, journals.select_preprint(db, _journal(db, jid), p.user_id, body.manuscript_id))


def _sub(db: Session, jid: str, sid: str) -> PubSubmission:
    _journals_on()
    s = db.get(PubSubmission, sid)
    if s is None or s.journal_id != jid:
        raise NotFound("submission not found")
    return s


@router.post("/journals/{jid}/submissions/{sid}/decision", status_code=201)
def decide(jid: str, sid: str, body: DecisionIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    journals.decide(db, _journal(db, jid), p.user_id, sid, body.decision, body.reasoning)
    return journals.submission_view(db, _sub(db, jid, sid))


@router.post("/journals/{jid}/submissions/{sid}/consent")
def consent(jid: str, sid: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    journals.consent_to_publish(db, _sub(db, jid, sid), p.user_id)
    return {"ok": True}


@router.post("/journals/{jid}/submissions/{sid}/publish")
def publish(jid: str, sid: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return journals.submission_view(db, journals.publish_article(db, _journal(db, jid), p.user_id, sid))
