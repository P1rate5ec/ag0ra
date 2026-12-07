from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.core.groups import groups_of

from . import service
from .models import RefereeAudit, RefereeSession
from .screening import screen_questions

router = APIRouter(prefix="/referee", tags=["referee"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class Party(BaseModel):
    kind: str = Field(pattern="^(user|group)$")
    id: str = Field(max_length=64)


class ProposeIn(BaseModel):
    party_a: Party
    party_b: Party
    questions: list[str] = Field(min_length=1, max_length=5)
    purpose: str = Field(default="", max_length=1000)


class QuestionsIn(BaseModel):
    questions: list[str] = Field(min_length=1, max_length=5)


class ApproveIn(BaseModel):
    version: int


class SecretIn(BaseModel):
    content: str = Field(min_length=1, max_length=service.MAX_SECRET_CHARS)


def _view(db: Session, s: RefereeSession, user_id: str) -> dict:
    side = service.viewing_side(db, s, user_id)
    if side is None:
        raise NotFound("session not found")
    return service.to_dict(db, s, side)


@router.post("/screen")
def screen(body: QuestionsIn, me: Me) -> dict:
    qs, problems = screen_questions(body.questions)
    return {"ok": not problems, "questions": qs, "problems": {str(k): v for k, v in problems.items()}}


@router.post("/sessions")
def propose(body: ProposeIn, db: DB, me: Human) -> dict:
    s = service.propose(db, me.user_id, body.party_a.kind, body.party_a.id, body.party_b.kind, body.party_b.id,
                        body.questions, body.purpose)
    return _view(db, s, me.user_id)


@router.get("/sessions")
def mine(db: DB, me: Me) -> list[dict]:
    ids = {me.user_id, *(g.id for g in groups_of(db, me.user_id))}
    rows = db.execute(select(RefereeSession).where(
        RefereeSession.a_id.in_(ids) | RefereeSession.b_id.in_(ids))).scalars().all()
    return [service.to_dict(db, s, service.viewing_side(db, s, me.user_id)) for s in rows
            if service.viewing_side(db, s, me.user_id)]


@router.get("/sessions/{session_id}")
def get(session_id: str, db: DB, me: Me) -> dict:
    return _view(db, service.get_session(db, session_id), me.user_id)


@router.put("/sessions/{session_id}/questions")
def edit(session_id: str, body: QuestionsIn, db: DB, me: Human) -> dict:
    return _view(db, service.edit_questions(db, session_id, me.user_id, body.questions), me.user_id)


@router.post("/sessions/{session_id}/approve")
def approve(session_id: str, body: ApproveIn, db: DB, me: Human) -> dict:
    return _view(db, service.approve(db, session_id, me.user_id, body.version), me.user_id)


@router.post("/sessions/{session_id}/secret")
def secret(session_id: str, body: SecretIn, db: DB, me: Human) -> dict:
    return _view(db, service.submit_secret(db, session_id, me.user_id, body.content), me.user_id)


@router.post("/sessions/{session_id}/cancel")
def cancel(session_id: str, db: DB, me: Human) -> dict:
    return _view(db, service.cancel(db, session_id, me.user_id), me.user_id)


@router.get("/sessions/{session_id}/audit")
def audit(session_id: str, db: DB, me: Me) -> list[dict]:
    s = service.get_session(db, session_id)
    _view(db, s, me.user_id)
    rows = db.execute(select(RefereeAudit).where(RefereeAudit.session_id == s.id)
                      .order_by(RefereeAudit.created_at)).scalars().all()
    return [{"actor_id": a.actor_id, "action": a.action, "data": a.data, "at": service.iso(a.created_at)} for a in rows]
