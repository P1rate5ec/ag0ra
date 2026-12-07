"""Routes for "Has Anyone Tried This?". Every group route checks membership; askers see only their own tallies."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db

from . import service as svc

router = APIRouter(prefix="/tally", tags=["tally"])


class AskIn(BaseModel):
    text: str = Field(min_length=10, max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=10)
    k: int = svc.DEFAULT_K


class RespondIn(BaseModel):
    choice: str  # answer | count | silent
    tried: bool | None = None
    outcome: str | None = None  # worked | could_not_reproduce | mixed
    note: str | None = Field(default=None, max_length=1000)


class SettingsIn(BaseModel):
    opted_out: bool | None = None
    topics: list[str] | None = None


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@router.post("/questions")
def ask(body: AskIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    q = svc.ask(db, p.user_id, body.text, body.tags, body.k)
    return svc.question_view(db, q.id, p.user_id)


@router.get("/questions")
def my_questions(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.my_questions(db, p.user_id)


@router.get("/questions/{question_id}")
def question(question_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.question_view(db, question_id, p.user_id)


@router.get("/groups/{group_id}/inbox")
def inbox(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.inbox(db, group_id, p.user_id)


@router.post("/inbox/{delivery_id}/draft")
def draft(delivery_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.draft(db, delivery_id, p.user_id)


@router.post("/inbox/{delivery_id}/respond")
def respond(delivery_id: str, body: RespondIn, p: Principal = Depends(require_human),
            db: Session = Depends(get_db)) -> dict:
    return svc.respond(db, delivery_id, p.user_id, body.choice, body.tried, body.outcome, body.note)


@router.put("/groups/{group_id}/settings")
def settings(group_id: str, body: SettingsIn, p: Principal = Depends(require_human),
             db: Session = Depends(get_db)) -> dict:
    return svc.set_settings(db, group_id, p.user_id, body.opted_out, body.topics)


@router.post("/groups/{group_id}/notes")
def add_note(group_id: str, body: NoteIn, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.add_note(db, group_id, p.user_id, body.text)


@router.get("/groups/{group_id}/notes")
def notes(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.list_notes(db, group_id, p.user_id)
