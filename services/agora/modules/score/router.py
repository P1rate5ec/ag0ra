from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.core.groups import groups_of

from . import service
from .models import ScoreProposal

router = APIRouter(prefix="/score", tags=["score"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class ProposalIn(BaseModel):
    model_group_id: str
    data_group_id: str
    title: str = Field(min_length=1, max_length=200)
    metrics: list[str]
    sheet_schema: dict
    visibility: str = "parties"
    price_minor: int = 0
    currency: str = "USD"


class ManifestIn(BaseModel):
    group_id: str
    items: list[dict] = Field(min_length=1, max_length=200)


@router.post("/proposals")
def propose(body: ProposalIn, db: DB, me: Human) -> dict:
    p = service.propose(db, me.user_id, body.model_group_id, body.data_group_id, body.title, body.metrics,
                        body.sheet_schema, body.visibility, body.price_minor, body.currency)
    return service.to_dict(db, p, me.user_id)


@router.get("/proposals")
def mine(db: DB, me: Me) -> list[dict]:
    gids = [g.id for g in groups_of(db, me.user_id)]
    if not gids:
        return []
    rows = db.execute(select(ScoreProposal).where(or_(ScoreProposal.model_group_id.in_(gids),
                                                      ScoreProposal.data_group_id.in_(gids)))).scalars()
    return [service.to_dict(db, p, me.user_id) for p in rows]


@router.get("/proposals/{pid}")
def get(pid: str, db: DB, me: Me) -> dict:
    return service.to_dict(db, service.get(db, pid, me.user_id), me.user_id)


@router.post("/proposals/{pid}/approve")
def approve(pid: str, db: DB, me: Human) -> dict:
    return service.to_dict(db, service.approve(db, service.get(db, pid, me.user_id), me.user_id), me.user_id)


@router.post("/proposals/{pid}/reject")
def reject(pid: str, db: DB, me: Human) -> dict:
    return service.to_dict(db, service.reject(db, service.get(db, pid, me.user_id), me.user_id), me.user_id)


@router.post("/proposals/{pid}/manifest")
def manifest(pid: str, body: ManifestIn, db: DB, me: Me) -> dict:
    p = service.submit_manifest(db, service.get(db, pid, me.user_id), me.user_id, body.group_id, body.items)
    return service.to_dict(db, p, me.user_id)


@router.post("/proposals/{pid}/inputs")
async def stage_input(pid: str, request: Request, db: DB, me: Me, group_id: str = Query(...),
                      name: str = Query(..., max_length=256)) -> dict:
    """Raw body = the bytes of a sealed manifest item; staged read-only on the ground (model side: /in/a, with the
    scoring entrypoint; data side: /in/b). Forwards to `neutralground.api.stage_input` (which checks the hash)."""
    return service.stage_input(db, service.get(db, pid, me.user_id), me.user_id, group_id, name,
                               await request.body())


@router.post("/proposals/{pid}/run")
def run(pid: str, db: DB, me: Human) -> dict:
    return service.to_dict(db, service.run(db, service.get(db, pid, me.user_id), me.user_id), me.user_id)


@router.post("/proposals/{pid}/sign")
def sign(pid: str, db: DB, me: Human) -> dict:
    return service.to_dict(db, service.sign(db, service.get(db, pid, me.user_id), me.user_id), me.user_id)


@router.post("/proposals/{pid}/wipe")
def wipe(pid: str, db: DB, me: Human) -> dict:
    return service.to_dict(db, service.wipe(db, service.get(db, pid, me.user_id), me.user_id), me.user_id)


@router.get("/public/{pid}")
def public(pid: str, db: DB) -> dict:
    p = db.get(ScoreProposal, pid)
    if p is None or p.visibility != "public" or not service.released(p):
        raise NotFound("score sheet not found")
    return service.public_dict(p)
