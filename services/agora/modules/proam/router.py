from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_member_human, require_moderator
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.modules.staffaudit import api as staffaudit

from . import service as svc
from .models import PAClaim, PARequest, PASubmission

router = APIRouter(prefix="/proam", tags=["proam"])


class EquipIn(BaseModel):
    kind: str
    detail: str = Field(default="", max_length=200)


class ProfileIn(BaseModel):
    skills: list[str] = Field(default_factory=list, max_length=30)
    equipment: list[EquipIn] = Field(default_factory=list, max_length=30)
    region: str = Field(default="", max_length=40)
    bio: str = Field(default="", max_length=1000)
    visible: bool = True


class RequestIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    kind: str
    specs: str = Field(min_length=10, max_length=10000)
    data_format: dict[str, Any]
    deadline: datetime | None = None
    region: str = Field(default="", max_length=40)
    required_equipment: list[str] = Field(default_factory=list, max_length=10)
    required_skills: list[str] = Field(default_factory=list, max_length=10)
    credit_type: str = "acknowledgement"
    credit_group_id: str | None = None
    pay_amount_minor: int | None = Field(default=None, ge=1)
    currency: str = Field(default="USD", max_length=3)
    safety_notes: str = Field(default="", max_length=3000)
    declared_hazards: bool = False
    declared_human_subjects: bool = False
    declared_protected_species: bool = False
    max_takers: int = Field(default=3, ge=1, le=20)


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=500)


class DecideIn(BaseModel):
    accept: bool
    note: str = Field(default="", max_length=500)


class SubmitIn(BaseModel):
    metadata: dict[str, Any]
    notes: str = Field(default="", max_length=3000)
    links: list[str] = Field(default_factory=list, max_length=10)


@router.put("/profile")
def put_profile(body: ProfileIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    data = body.model_dump()
    return svc.profile_view(db, svc.upsert_profile(db, p.user_id, data))


@router.get("/profile")
def my_profile(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    prof = svc.profile_of(db, p.user_id)
    if prof is None:
        raise NotFound("no profile")
    return svc.profile_view(db, prof)


@router.get("/profiles/{uid}")
def profile(uid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    prof = svc.profile_of(db, uid)
    if prof is None or (not prof.visible and uid != p.user_id) or svc._blocked(db, uid, p.user_id):
        raise NotFound("no profile")
    return svc.profile_view(db, prof)


@router.post("/requests", status_code=201)
def create(body: RequestIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return svc.request_view(svc.create_request(db, p.user_id, body.model_dump()), owner=True)


@router.get("/requests")
def open_requests(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.open_for(db, p.user_id)


@router.get("/requests/mine")
def my_requests(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(PARequest).where(PARequest.requester_id == p.user_id).order_by(PARequest.created_at.desc())).scalars()
    return [svc.request_view(r, True) for r in rows]


@router.get("/requests/{rid}")
def get(rid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    r = svc.visible_request(db, rid, p.user_id)
    return svc.request_view(r, owner=r.requester_id == p.user_id)


@router.get("/requests/{rid}/matches")
def matches(rid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    r = svc.get_request(db, rid)
    if r.requester_id != p.user_id:
        raise NotFound("request not found")
    return svc.matches(db, r)


@router.get("/requests/{rid}/claims")
def claims(rid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    r = svc.get_request(db, rid)
    if r.requester_id != p.user_id:
        raise NotFound("request not found")
    out = []
    for c in db.execute(select(PAClaim).where(PAClaim.request_id == rid)).scalars():
        prof = svc.profile_of(db, c.user_id)
        out.append({"id": c.id, "user_id": c.user_id, "status": c.status, "note": c.note, "tier": prof.tier if prof else None,
                    "escrow_deal_id": c.escrow_deal_id})
    return out


@router.get("/requests/{rid}/submissions")
def submissions(rid: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    r = svc.get_request(db, rid)
    if r.requester_id != p.user_id:
        raise NotFound("request not found")
    return [{"id": s.id, "user_id": s.user_id, "metadata": s.metadata_, "notes": s.notes, "links": s.links, "status": s.status}
            for s in db.execute(select(PASubmission).where(PASubmission.request_id == rid)).scalars()]


@router.post("/requests/{rid}/claim", status_code=201)
def claim(rid: str, body: NoteIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    r = svc.visible_request(db, rid, p.user_id)
    c = svc.claim(db, r, p.user_id, body.note)
    return {"claim_id": c.id, "status": c.status}


@router.get("/claims/mine")
def my_claims(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.my_claims(db, p.user_id)


@router.post("/claims/{cid}/decide")
def assign(cid: str, body: DecideIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    c, r = svc.get_claim(db, cid)
    c = svc.assign(db, c, r, p.user_id, body.accept)
    return {"status": c.status, "escrow_deal_id": c.escrow_deal_id}


@router.post("/claims/{cid}/withdraw")
def withdraw(cid: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    c, _ = svc.get_claim(db, cid)
    return {"status": svc.withdraw(db, c, p.user_id).status}


@router.post("/claims/{cid}/submissions", status_code=201)
def submit(cid: str, body: SubmitIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    c, r = svc.get_claim(db, cid)
    s = svc.submit(db, c, r, p.user_id, body.metadata, body.notes, body.links)
    return {"submission_id": s.id, "status": s.status}


@router.post("/submissions/{sid}/decide")
def decide(sid: str, body: DecideIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    s = db.get(PASubmission, sid)
    if s is None:
        raise NotFound("submission not found")
    s = svc.decide(db, s, p.user_id, body.accept, body.note)
    prof = svc.profile_of(db, s.user_id)
    return {"status": s.status, "hobbyist_tier": prof.tier if prof else None}


@router.get("/review-queue")
def queue(p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(PARequest).where(PARequest.status == "pending_review").order_by(PARequest.created_at)).scalars()
    return staffaudit.audited(db, p, "proam.review_queue", [svc.request_view(r, True) for r in rows], ("proam_queue", None))


@router.post("/review-queue/{rid}")
def review(rid: str, body: DecideIn, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    return staffaudit.audited(db, p, "proam.review", svc.request_view(svc.review(db, svc.get_request(db, rid), p.user_id,
                              body.accept, body.note), True), ("proam_request", rid))
