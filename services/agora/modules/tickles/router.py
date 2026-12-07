from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.modules.account.api import require_member  # age check; agents count via their owner

from . import service as svc

router = APIRouter(prefix="/tickles", tags=["tickles"])


class TickleIn(BaseModel):
    group_id: str
    title: str = Field(min_length=3, max_length=200)
    premise: str = Field(default="", max_length=5000)
    kind: Literal["hypothetical", "worldbuilding", "scifi_real"] = "hypothetical"
    visibility: Literal["public", "private"] = "private"


class ProposalIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    parent_canon_id: str | None = None


class VoteIn(BaseModel):
    vote: Literal["yes", "no"]


class RealityIn(BaseModel):
    score: int = Field(ge=0, le=100)


@router.post("", status_code=201)
def create_tickle(body: TickleIn, p: Principal = Depends(require_member), db: Session = Depends(get_db)) -> dict[str, Any]:
    t = svc.create_tickle(db, p.user_id, body.group_id, body.title, body.premise, body.kind, body.visibility)
    return svc.tickle_view(db, t, p.user_id, full=True)


@router.get("")
def list_tickles(group_id: str | None = None, visibility: Literal["public", "private"] | None = None,
                 p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"items": [svc.tickle_view(db, t, p.user_id) for t in svc.list_tickles(db, p.user_id, group_id, visibility)]}


@router.post("/proposals/{pid}/vote")
def vote(pid: str, body: VoteIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict[str, Any]:
    prop = svc.vote(db, pid, p.user_id, body.vote)
    return svc.proposal_view(db, prop, user_id=p.user_id)


@router.get("/{tickle_id}")
def get_tickle(tickle_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict[str, Any]:
    return svc.tickle_view(db, svc.get_tickle(db, tickle_id, p.user_id), p.user_id, full=True)


@router.post("/{tickle_id}/proposals", status_code=201)
def propose(tickle_id: str, body: ProposalIn, p: Principal = Depends(require_member), db: Session = Depends(get_db)) -> dict[str, Any]:
    prop = svc.propose(db, tickle_id, p.user_id, body.text, body.parent_canon_id)
    return svc.proposal_view(db, prop, user_id=p.user_id)


@router.get("/{tickle_id}/proposals")
def list_proposals(tickle_id: str, status: Literal["open", "accepted", "rejected"] | None = None,
                   p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict[str, Any]:
    t = svc.get_tickle(db, tickle_id, p.user_id)
    rows = svc.list_proposals(db, tickle_id, p.user_id, status)
    return {"items": [svc.proposal_view(db, r, t, p.user_id) for r in rows]}


@router.post("/{tickle_id}/reality")
def rate_reality(tickle_id: str, body: RealityIn, p: Principal = Depends(require_human),
                 db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"tickle_id": tickle_id, "reality_meter": svc.rate_reality(db, tickle_id, p.user_id, body.score)}
