from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound

from . import service as svc
from .models import MHInvite, MHLab, MHStudy, MHSubmission

router = APIRouter(prefix="/manyhands", tags=["manyhands"])


class StudyIn(BaseModel):
    title: str = Field(max_length=300)
    summary: str = Field(default="", max_length=3000)
    protocol: str = Field(default="", max_length=20000)
    materials: list[str] = Field(default_factory=list, max_length=50)
    required_methods: list[str] = Field(default_factory=list, max_length=20)
    data_schema: dict[str, Any] = Field(default_factory=dict)
    target_labs: int = Field(default=20, ge=2, le=200)
    deadline: datetime | None = None
    authorship_rule: str = "alphabetical_by_lab"
    authorship_terms: str = Field(default="", max_length=3000)
    group_id: str | None = None


class StudyPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    summary: str | None = Field(default=None, max_length=3000)
    protocol: str | None = Field(default=None, max_length=20000)
    materials: list[str] | None = None
    required_methods: list[str] | None = None
    data_schema: dict[str, Any] | None = None
    target_labs: int | None = Field(default=None, ge=2, le=200)
    deadline: datetime | None = None
    authorship_rule: str | None = None
    authorship_terms: str | None = Field(default=None, max_length=3000)


class RecruitIn(BaseModel):
    query: str | None = Field(default=None, max_length=1000)
    limit: int = Field(default=20, ge=1, le=100)


class JoinIn(BaseModel):
    group_id: str
    terms_hash: str
    signed_name: str = Field(min_length=2, max_length=200)


class SubmitIn(BaseModel):
    data: list[dict[str, Any]]
    protocol_version: int
    deviations: list[str] = Field(max_length=50)  # required; use [] to declare "no deviations"


class DropIn(BaseModel):
    reason: str = Field(default="", max_length=500)


def _mine(db: Session, sid: str, p: Principal) -> MHStudy:
    s = svc.get_study(db, sid)
    if s.proposer_id != p.user_id:
        raise NotFound("study not found")
    return s


def _visible(db: Session, sid: str, p: Principal) -> MHStudy:
    """Frozen studies are discoverable by any signed-in human; drafts only by the proposer."""
    s = svc.get_study(db, sid)
    if s.status == "draft" and s.proposer_id != p.user_id:
        raise NotFound("study not found")
    return s


@router.get("/terms-template")
def terms_template() -> dict:
    return {"rules": svc.RULES, "text": "Every participating lab that returns valid data is an author; the order rule is stated up front.",
            "disclaimer": svc.DISCLAIMER}


@router.post("/studies", status_code=201)
def create(body: StudyIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    s = svc.create_study(db, p.user_id, body.model_dump())
    return svc.public_view(db, s)


@router.get("/studies")
def list_open(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(MHStudy).where(MHStudy.status == "recruiting").order_by(MHStudy.created_at.desc()).limit(50)).scalars()
    return [svc.public_view(db, s) for s in rows if not svc._blocked(db, s.proposer_id, p.user_id)]


@router.get("/mine")
def mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    prop = db.execute(select(MHStudy).where(MHStudy.proposer_id == p.user_id)).scalars().all()
    labs = db.execute(select(MHLab).where(MHLab.rep_user_id == p.user_id)).scalars().all()
    inv = db.execute(select(MHInvite).where(MHInvite.user_id == p.user_id, MHInvite.status == "invited")).scalars().all()
    return {"proposed": [{"id": s.id, "title": s.title, "status": s.status} for s in prop],
            "labs": [{"study_id": lab.study_id, "lab_id": lab.id, "status": lab.status} for lab in labs],
            "invites": [{"study_id": i.study_id, "why": i.why} for i in inv]}


@router.get("/studies/{sid}")
def get(sid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.public_view(db, _visible(db, sid, p))


@router.patch("/studies/{sid}")
def patch(sid: str, body: StudyPatch, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    s = _mine(db, sid, p)
    return svc.public_view(db, svc.edit_study(db, s, body.model_dump(exclude_unset=True)))


@router.post("/studies/{sid}/freeze")
def freeze(sid: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.public_view(db, svc.freeze(db, _mine(db, sid, p)))


@router.post("/studies/{sid}/recruit")
def recruit(sid: str, body: RecruitIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return {"invited": svc.recruit(db, _mine(db, sid, p), body.query, body.limit)}


@router.post("/studies/{sid}/join", status_code=201)
def join(sid: str, body: JoinIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    s = _visible(db, sid, p)
    lab = svc.join(db, s, p.user_id, body.group_id, body.terms_hash, body.signed_name)
    return {"lab_id": lab.id, "status": lab.status, "signed_at": lab.signed_at.isoformat()}


@router.post("/studies/{sid}/decline")
def decline(sid: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    inv = db.execute(select(MHInvite).where(MHInvite.study_id == sid, MHInvite.user_id == p.user_id)).scalar_one_or_none()
    if inv is None:
        raise NotFound("no invitation")
    inv.status = "declined"
    return {"status": "declined"}


@router.get("/studies/{sid}/labs")
def labs(sid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    s = _visible(db, sid, p)
    if not svc.is_participant(db, s, p.user_id):
        raise NotFound("study not found")
    return [{"lab_id": lab.id, "lab_name": lab.lab_name, "status": lab.status, "signed_at": lab.signed_at.isoformat()}
            for lab in svc.labs_of(db, sid)]  # statuses only: no data until release


@router.post("/studies/{sid}/dropout")
def dropout(sid: str, body: DropIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    s = _visible(db, sid, p)
    lab = svc.get_lab_for(db, s, p.user_id)
    if lab is None:
        raise NotFound("you are not a lab in this study")
    return {"status": svc.dropout(db, s, lab, body.reason).status}


@router.post("/studies/{sid}/submissions", status_code=201)
def submit(sid: str, body: SubmitIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    s = _visible(db, sid, p)
    lab = svc.get_lab_for(db, s, p.user_id)
    if lab is None:
        raise NotFound("you are not a lab in this study")
    sub = svc.submit(db, s, lab, p.user_id, body.data, body.protocol_version, body.deviations)
    return {"submission_id": sub.id, "sha256": sub.sha256, "seal_id": sub.seal_id, "late": sub.late}


@router.get("/studies/{sid}/submissions/mine")
def my_submission(sid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    s = _visible(db, sid, p)
    lab = svc.get_lab_for(db, s, p.user_id)
    sub = db.execute(select(MHSubmission).where(MHSubmission.lab_id == lab.id)).scalar_one_or_none() if lab else None
    if sub is None:
        raise NotFound("no submission")
    return {"submission_id": sub.id, "sha256": sub.sha256, "seal_id": sub.seal_id, "late": sub.late, "rows": sub.rows,
            "deviations": sub.deviations}


@router.get("/studies/{sid}/progress")
def progress(sid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    s = _visible(db, sid, p)
    if not svc.is_participant(db, s, p.user_id):
        raise NotFound("study not found")
    labs_ = svc.labs_of(db, sid)
    ok, why = svc.release_ready(db, s)
    return {"signed": len(labs_), "submitted": len([x for x in labs_ if x.status == "submitted"]),
            "dropped": len([x for x in labs_ if x.status == "dropped"]), "release_ready": ok, "reason": why}


@router.post("/studies/{sid}/release")
def release(sid: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return {"status": svc.release(db, _mine(db, sid, p)).status}


@router.get("/studies/{sid}/results")
def results(sid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    s = _visible(db, sid, p)
    if not svc.is_participant(db, s, p.user_id):
        raise NotFound("study not found")
    if s.status != "released":
        ok, _ = svc.release_ready(db, s)
        if ok and svc.submissions(db, sid):
            svc.release(db, s)  # lazy auto-release once the deadline has passed or all labs are in
    if s.status != "released":
        raise Forbidden("results stay blinded until the deadline or until all labs are in")
    return {"pooled": s.pooled, "released_at": s.released_at.isoformat() if s.released_at else None,
            "manuscript_id": s.manuscript_id}
