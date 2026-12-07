"""The Folklore File routes. Behind AGORA_FLAG_FOLKLORE (off by default: needs legal review)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_moderator
from agora.core.db import get_db
from agora.modules.staffaudit import api as staffaudit

from . import service


def _flag() -> None:
    if not service.flag_enabled():
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(prefix="/folklore", tags=["folklore"], dependencies=[Depends(_flag)])


class StatementIn(BaseModel):
    scope_kind: str
    scope_name: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=1000)


class VoteIn(BaseModel):
    vote: str


class ReportIn(BaseModel):
    reason: str = Field(default="report", max_length=200)


class ModerateIn(BaseModel):
    action: str


@router.post("/statements", status_code=201)
def submit(body: StatementIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    st = service.submit(db, p.user_id, body.scope_kind, body.scope_name, body.text)
    return {"id": st.id, "status": st.status}


@router.get("/statements/mine")
def mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return service.mine(db, p.user_id)


@router.post("/statements/{statement_id}/withdraw")
def withdraw(statement_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    service.withdraw(db, p.user_id, statement_id)
    return {"status": "withdrawn"}


@router.get("/reviews")
def reviews(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return service.pending_reviews(db, p.user_id)


@router.post("/reviews/{review_id}")
def vote(review_id: str, body: VoteIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    service.vote(db, p.user_id, review_id, body.vote)
    return {"recorded": True}


@router.get("/entries")
def entries(scope_kind: str = "", scope_name: str = "", p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return service.entries(db, scope_kind, scope_name)


@router.post("/entries/{statement_id}/report")
def report(statement_id: str, body: ReportIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return service.report(db, p.user_id, statement_id, body.reason)


@router.post("/admin/statements/{statement_id}")
def moderate(statement_id: str, body: ModerateIn, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)):
    return staffaudit.audited(db, p, "folklore.moderate", service.moderate(db, statement_id, body.action),
                              ("folklore_statement", statement_id))


@router.post("/admin/maintenance")
def maintenance(p: Principal = Depends(require_moderator), db: Session = Depends(get_db)):
    return service.run_maintenance(db)
