from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_admin, require_human, require_member_human
from agora.core.db import get_db

from . import ai
from . import service as svc

router = APIRouter(prefix="/coldread", tags=["coldread"])


class SubmitIn(BaseModel):
    title: str = Field(default="", max_length=300)
    abstract: str = Field(max_length=5000)
    target: str = "anyone"
    target_field: str = Field(default="", max_length=200)


class VolunteerIn(BaseModel):
    active: bool = True


class OpenIn(BaseModel):
    ack_confidentiality: bool = False


class AnswerIn(BaseModel):
    about: str = Field(max_length=2500)
    found: str = Field(max_length=2500)
    matters: str = Field(max_length=2500)
    confused: str = Field(max_length=2500)


class HelpfulIn(BaseModel):
    helpful: bool
    note: str = Field(default="", max_length=1500)


@router.post("/volunteer")
def volunteer(body: VolunteerIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return svc.volunteer(db, p.user_id, body.active)


@router.post("/submissions")
def submit(body: SubmitIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return svc.submit(db, p.user_id, body.abstract, body.title, body.target, body.target_field)


@router.get("/submissions/{sub_id}")
def submission(sub_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.author_view(db, sub_id, p.user_id)


@router.delete("/submissions/{sub_id}")
def delete(sub_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    svc.delete_submission(db, sub_id, p.user_id)
    return {"ok": True}


@router.post("/submissions/{sub_id}/compare")
def compare(sub_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return ai.compare(db, sub_id, p.user_id)


@router.post("/submissions/{sub_id}/ai-reader")
def ai_reader(sub_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return ai.add_ai_reader(db, sub_id, p.user_id)


@router.post("/readings/{reading_id}/helpful")
def helpful(reading_id: str, body: HelpfulIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.mark_helpful(db, reading_id, p.user_id, body.helpful, body.note)


@router.get("/invitations")
def invitations(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.invitations(db, p.user_id)


@router.post("/reads/{assignment_id}/open")
def open_read(assignment_id: str, body: OpenIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.open_read(db, assignment_id, p.user_id, body.ack_confidentiality)


@router.post("/reads/{assignment_id}/answer")
def answer(assignment_id: str, body: AnswerIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.answer(db, assignment_id, p.user_id, body.model_dump())


@router.post("/maintenance")
def maintenance(_: Principal = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    return svc.maintenance(db)
