from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_admin, require_human
from agora.core.db import get_db
from agora.core.errors import BadRequest, NotFound

from . import service
from .models import FVModel, Question

router = APIRouter(prefix="/fieldverdict", tags=["fieldverdict"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]
Admin = Annotated[Principal, Depends(require_admin)]


class ModelIn(BaseModel):
    label: str
    vendor: str
    vendor_domains: list[str] = Field(default_factory=list)
    provider: str = "fake"
    zero_retention: bool = False


class QuestionIn(BaseModel):
    field: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=8000)
    is_gold: bool = False
    decoy: str = ""


class ConflictIn(BaseModel):
    vendor: str = Field(min_length=1, max_length=120)


class VoteIn(BaseModel):
    choice: str


@router.get("/me")
def me_info(db: DB, me: Me) -> dict:
    return {"verified_fields": sorted(service.verified_fields(db, me.user_id)),
            "conflicted_vendors": sorted(service.conflicted_vendors(db, me.user_id))}


@router.post("/conflicts")
def declare(body: ConflictIn, db: DB, me: Human) -> dict:
    service.declare_conflict(db, me.user_id, body.vendor)
    return {"conflicted_vendors": sorted(service.conflicted_vendors(db, me.user_id))}


@router.post("/questions")
def contribute(body: QuestionIn, db: DB, me: Human) -> dict:
    q = service.contribute(db, me.user_id, body.field, body.text, body.is_gold, body.decoy)
    return {"id": q.id, "field": q.field, "status": q.status, "retire_at": q.retire_at.isoformat(), "is_gold": q.is_gold}


@router.get("/questions/mine")
def my_questions(db: DB, me: Me) -> list[dict]:
    rows = db.execute(select(Question).where(Question.owner_id == me.user_id)).scalars()
    return [{"id": q.id, "field": q.field, "status": q.status, "is_gold": q.is_gold,
             "text": service._dec(q.nonce, q.ciphertext, q.id)} for q in rows]


@router.post("/questions/{qid}/retire")
def retire(qid: str, db: DB, me: Me) -> dict:
    q = db.get(Question, qid)
    if q is None or q.owner_id != me.user_id:
        raise NotFound("question not found")
    q.status = "retired"
    return {"id": q.id, "status": q.status}


@router.get("/fields/{field}/matchup")
def matchup(field: str, db: DB, me: Human, include_own: bool = False) -> dict:
    return service.next_matchup(db, me.user_id, field, include_own)


@router.post("/matchups/{mid}/vote")
def vote(mid: str, body: VoteIn, db: DB, me: Human) -> dict:
    mu = service.vote(db, me.user_id, mid, body.choice)
    return {"matchup_id": mu.id, "choice": mu.choice}


@router.get("/leaderboard/{field}")
def leaderboard(field: str, db: DB) -> dict:
    return service.leaderboard(db, field)


@router.post("/admin/models")
def add_model(body: ModelIn, db: DB, _: Admin) -> dict:
    from agora.core.config import get_settings

    from .runners import is_fake

    if is_fake(body.provider) and get_settings().is_production:
        raise BadRequest("fake model providers are for dev and tests only; use builtin:<tier> or llm[:<tier>]")
    m = FVModel(**body.model_dump())
    db.add(m)
    db.flush()
    return {"id": m.id, "label": m.label, "vendor": m.vendor}


@router.post("/admin/fields/{field}/collect")
def collect(field: str, db: DB, _: Admin) -> dict:
    return {"answers_created": service.collect_answers(db, field)}


@router.post("/admin/rotate")
def rotate(db: DB, _: Admin) -> dict:
    return {"retired": service.retire_due(db)}
