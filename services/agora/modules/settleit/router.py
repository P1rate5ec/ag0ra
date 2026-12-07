from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_adult_human, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import service as svc
from .models import SIDispute

router = APIRouter(prefix="/settleit", tags=["settleit"])


class CreateIn(BaseModel):
    other_user_id: str
    topic: str = Field(min_length=3, max_length=300)
    source_kind: str = "none"
    source_ref: str = Field(default="", max_length=200)


class ClaimIn(BaseModel):
    claim: str | None = Field(default=None, max_length=3000)
    would_change_mind: str | None = Field(default=None, max_length=3000)
    prediction: str | None = Field(default=None, max_length=3000)


class TestIn(BaseModel):
    protocol: str = Field(min_length=10, max_length=10000)
    success_criteria: dict[str, str]
    inconclusive_criteria: str = Field(min_length=3, max_length=3000)


class SignIn(BaseModel):
    version: int


class LabIn(BaseModel):
    lab_user_id: str
    amount_minor: int | None = Field(default=None, ge=1)
    currency: str = "USD"


class AnswerIn(BaseModel):
    accept: bool


class ResultIn(BaseModel):
    outcome: str
    observations: str = Field(default="", max_length=10000)
    data_sha256: str | None = Field(default=None, pattern="^[0-9a-fA-F]{64}$")


class RespIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class ConsentIn(BaseModel):
    publish: bool


def _brief(d: SIDispute) -> dict[str, Any]:
    return {"id": d.id, "topic": d.topic, "status": d.status, "party_a_id": d.party_a_id, "party_b_id": d.party_b_id,
            "current_version": d.current_version, "sealed_version": d.sealed_version, "seal_id": d.seal_id,
            "lab_user_id": d.lab_user_id, "lab_approved_by": d.lab_approved_by, "escrow_deal_id": d.escrow_deal_id,
            "escrow_note": d.escrow_note, "publish_consent": d.publish_consent}


@router.post("/disputes", status_code=201)
def create(body: CreateIn, p: Principal = Depends(require_adult_human), db: Session = Depends(get_db)) -> dict:
    return _brief(svc.create(db, p.user_id, body.other_user_id, body.topic, body.source_kind, body.source_ref))


@router.get("/disputes")
def mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(SIDispute).where(or_(SIDispute.party_a_id == p.user_id, SIDispute.party_b_id == p.user_id,
                                                  SIDispute.lab_user_id == p.user_id)).order_by(SIDispute.created_at.desc())).scalars()
    return [_brief(d) for d in rows]


@router.get("/disputes/{did}")
def get(did: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    d = svc.get(db, did, p.user_id)
    out = _brief(d)
    out["page"] = svc.page(db, d)
    return out


@router.post("/disputes/{did}/respond")
def respond_invite(did: str, body: AnswerIn, p: Principal = Depends(require_adult_human), db: Session = Depends(get_db)) -> dict:
    return _brief(svc.respond_invite(db, svc.get(db, did, p.user_id), p.user_id, body.accept))


@router.put("/disputes/{did}/claim")
def set_claim(did: str, body: ClaimIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    d = svc.get(db, did, p.user_id)
    c = svc.set_claim(db, d, p.user_id, body.model_dump(exclude_unset=True, exclude_none=True))
    return {"claim": c.claim, "would_change_mind": c.would_change_mind, "prediction": c.prediction}


@router.post("/disputes/{did}/tests", status_code=201)
def propose(did: str, body: TestIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    t = svc.propose_test(db, svc.get(db, did, p.user_id), p.user_id, body.protocol, body.success_criteria, body.inconclusive_criteria)
    return {"version": t.version, "outcomes": t.success_criteria}


@router.post("/disputes/{did}/sign")
def sign(did: str, body: SignIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return _brief(svc.sign(db, svc.get(db, did, p.user_id), p.user_id, body.version))


@router.get("/disputes/{did}/lab-candidates")
def candidates(did: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    d = svc.get(db, did, p.user_id)
    svc.require_party(d, p.user_id)
    return svc.candidates(db, d)


@router.post("/disputes/{did}/lab")
def propose_lab(did: str, body: LabIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    pay = {"amount_minor": body.amount_minor, "currency": body.currency} if body.amount_minor else None
    return _brief(svc.propose_lab(db, svc.get(db, did, p.user_id), p.user_id, body.lab_user_id, pay))


@router.post("/disputes/{did}/lab/approve")
def approve_lab(did: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return _brief(svc.approve_lab(db, svc.get(db, did, p.user_id), p.user_id))


@router.post("/disputes/{did}/lab/reject")
def reject_lab(did: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return _brief(svc.reject_lab(db, svc.get(db, did, p.user_id), p.user_id))


@router.post("/disputes/{did}/lab/answer")
def lab_answer(did: str, body: AnswerIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return _brief(svc.lab_answer(db, svc.get(db, did, p.user_id), p.user_id, body.accept))


@router.post("/disputes/{did}/result", status_code=201)
def result(did: str, body: ResultIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    r = svc.submit_result(db, svc.get(db, did, p.user_id), p.user_id, body.outcome, body.observations, body.data_sha256)
    return {"outcome": r.outcome, "sha256": r.sha256, "seal_id": r.seal_id}


@router.post("/disputes/{did}/responses", status_code=201)
def respond(did: str, body: RespIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    svc.respond(db, svc.get(db, did, p.user_id), p.user_id, body.text)
    return {"ok": True}


@router.put("/disputes/{did}/publish")
def publish(did: str, body: ConsentIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return _brief(svc.consent_publish(db, svc.get(db, did, p.user_id), p.user_id, body.publish))


@router.get("/public/{did}")
def public(did: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    d = db.get(SIDispute, did)
    if (not svc.publish_flag() or d is None or d.status != "resulted"
            or set(d.publish_consent) < {d.party_a_id, d.party_b_id}):
        raise NotFound("not found")
    return svc.page(db, d, public=True)
