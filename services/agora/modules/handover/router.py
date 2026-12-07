"""Routes for "Unfinished Business": exit interviews (leaver only) and stalled projects (members / matched people)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_adult_human, require_human
from agora.core.db import get_db

from . import interview as iv
from . import stalled as st

router = APIRouter(prefix="/handover", tags=["handover"])


class AnswerIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


class DraftIn(BaseModel):
    text: str = Field(min_length=1, max_length=50000)


class DecideIn(BaseModel):
    approve: bool


class ProjectIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(default="", max_length=5000)
    skills: list[str] = Field(default_factory=list, max_length=15)
    credit_offered: str = Field(min_length=1, max_length=1000)


class InterestIn(BaseModel):
    interested: bool


class TermsIn(BaseModel):
    terms: str = Field(min_length=1, max_length=2000)


class AcceptIn(BaseModel):
    accept: bool


@router.get("/interviews")
def my_interviews(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return iv.mine(db, p.user_id)


@router.get("/interviews/{interview_id}")
def get_interview(interview_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return iv.view(db, interview_id, p.user_id)


@router.post("/interviews/{interview_id}/answer")
def answer(interview_id: str, body: AnswerIn, p: Principal = Depends(require_human),
           db: Session = Depends(get_db)) -> dict:
    return iv.answer(db, interview_id, p.user_id, body.text)


@router.post("/interviews/{interview_id}/draft")
def draft(interview_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return iv.make_draft(db, interview_id, p.user_id)


@router.put("/interviews/{interview_id}/draft")
def edit_draft(interview_id: str, body: DraftIn, p: Principal = Depends(require_human),
               db: Session = Depends(get_db)) -> dict:
    return iv.edit_draft(db, interview_id, p.user_id, body.text)


@router.post("/interviews/{interview_id}/decide")
def decide(interview_id: str, body: DecideIn, p: Principal = Depends(require_human),
           db: Session = Depends(get_db)) -> dict:
    return iv.decide(db, interview_id, p.user_id, body.approve)


@router.get("/groups/{group_id}/handovers")
def group_handovers(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return iv.group_handovers(db, group_id, p.user_id)


@router.post("/groups/{group_id}/stalled")
def create_project(group_id: str, body: ProjectIn, p: Principal = Depends(require_human),
                   db: Session = Depends(get_db)) -> dict:
    return st.create(db, group_id, p.user_id, body.title, body.summary, body.skills, body.credit_offered)


@router.get("/groups/{group_id}/stalled")
def list_projects(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return st.list_for_group(db, group_id, p.user_id)


@router.post("/stalled/{project_id}/match")
def match(project_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return st.find_matches(db, project_id, p.user_id)


@router.post("/stalled/{project_id}/matches/{match_id}/terms")
def propose_terms(project_id: str, match_id: str, body: TermsIn, p: Principal = Depends(require_human),
                  db: Session = Depends(get_db)) -> dict:
    return st.propose_terms(db, project_id, match_id, p.user_id, body.terms)


@router.get("/offers")
def offers(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return st.my_offers(db, p.user_id)


@router.post("/offers/{match_id}/interest")
def interest(match_id: str, body: InterestIn, p: Principal = Depends(require_adult_human),
             db: Session = Depends(get_db)) -> dict:
    return st.express_interest(db, match_id, p.user_id, body.interested)


@router.post("/offers/{match_id}/accept")
def accept(match_id: str, body: AcceptIn, p: Principal = Depends(require_adult_human), db: Session = Depends(get_db)) -> dict:
    return st.accept_terms(db, match_id, p.user_id, body.accept)
