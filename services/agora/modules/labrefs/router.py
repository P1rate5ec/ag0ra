"""Two-Way References routes. Behind AGORA_FLAG_LABREFS (off by default: needs legal review)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db

from . import conversations as conv
from . import service


def _flag() -> None:
    if not service.flag_enabled():
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(prefix="/labrefs", tags=["labrefs"], dependencies=[Depends(_flag)])


class LabIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    pi_orcid: str = Field(min_length=4, max_length=64)
    institution_domain: str = Field(default="", max_length=200)


class ClaimIn(BaseModel):
    status: str = "former"
    evidence: str


class OpenIn(BaseModel):
    open_to_questions: bool


class InquiryIn(BaseModel):
    lab_id: str


class RespondIn(BaseModel):
    accept: bool


class AnswersIn(BaseModel):
    mentoring: int
    hours: int
    authorship_fairness: int
    funding_stability: int
    would_join_again: str


class MessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class ReportIn(BaseModel):
    reason: str = Field(default="abuse", max_length=200)
    close: bool = False


@router.get("/labs")
def list_labs(q: str = "", p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return [service.lab_view(lab) for lab in service.list_labs(db, q)]


@router.post("/labs", status_code=201)
def create_lab(body: LabIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return service.lab_view(service.create_lab(db, p.user_id, body.name, body.pi_orcid, body.institution_domain))


@router.get("/labs/{lab_id}/availability")
def availability(lab_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Only a yes/no: never the number of eligible people."""
    return {"inquiry_allowed": service.pool_ok(db, lab_id, p.user_id)}


@router.post("/labs/{lab_id}/affiliations", status_code=201)
def claim(lab_id: str, body: ClaimIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return service.aff_view(service.claim_affiliation(db, p.user_id, lab_id, body.status, body.evidence))


@router.get("/affiliations/me")
def my_affiliations(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return [service.aff_view(a) for a in service.my_affiliations(db, p.user_id)]


@router.patch("/affiliations/{aff_id}")
def set_open(aff_id: str, body: OpenIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return service.aff_view(service.set_open(db, p.user_id, aff_id, body.open_to_questions))


@router.post("/inquiries", status_code=201)
def open_inquiry(body: InquiryIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    inq = conv.open_inquiry(db, p.user_id, body.lab_id)
    return conv.inquiry_view(db, p.user_id, inq.id)


@router.get("/inquiries")
def my_inquiries(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return conv.my_inquiries(db, p.user_id)


@router.get("/inquiries/{inquiry_id}")
def get_inquiry(inquiry_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return conv.inquiry_view(db, p.user_id, inquiry_id)


@router.post("/inquiries/{inquiry_id}/close")
def close_inquiry(inquiry_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    conv.close_inquiry(db, p.user_id, inquiry_id)
    return {"status": "closed"}


@router.get("/inbox")
def inbox(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return conv.inbox(db, p.user_id)


@router.post("/invites/{invite_id}/respond")
def respond(invite_id: str, body: RespondIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    return conv.respond_invite(db, p.user_id, invite_id, body.accept)


@router.get("/threads/{thread_id}")
def get_thread(thread_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return conv.thread_view(db, p.user_id, thread_id)


@router.post("/threads/{thread_id}/answers")
def answers(thread_id: str, body: AnswersIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    conv.submit_answers(db, p.user_id, thread_id, body.model_dump())
    return conv.thread_view(db, p.user_id, thread_id)


@router.post("/threads/{thread_id}/messages", status_code=201)
def post_message(thread_id: str, body: MessageIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    return conv.post_message(db, p.user_id, thread_id, body.body)


@router.post("/threads/{thread_id}/report")
def report(thread_id: str, body: ReportIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return conv.report_thread(db, p.user_id, thread_id, body.reason, body.close)
