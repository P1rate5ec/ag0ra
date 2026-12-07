from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import (
    Principal,
    get_principal,
    require_admin,
    require_human,
    require_member_human,
    require_moderator,
)
from agora.core.db import get_db
from agora.modules.account.api import require_member
from agora.modules.staffaudit import api as staffaudit

from . import service as svc

router = APIRouter(prefix="/favorloops", tags=["favorloops"])


class ItemIn(BaseModel):
    kind: str
    category: str = "skill"
    title: str = Field(max_length=300)
    description: str = Field(default="", max_length=3000)
    tags: list[str] = Field(default_factory=list, max_length=12)
    hours: float = 1.0
    region: str = Field(default="", max_length=64)
    remote_ok: bool = True
    constraints: dict = Field(default_factory=dict)


class AnswerIn(BaseModel):
    accept: bool


class LegIn(BaseModel):
    status: str
    note: str = Field(default="", max_length=2000)


class ReviewIn(BaseModel):
    approve: bool


@router.post("/items")
def create_item(body: ItemIn, p: Principal = Depends(require_member), db: Session = Depends(get_db)) -> dict:
    """Humans publish directly; an AI agent's listing is a draft its owner must approve."""
    return svc.item_dict(svc.create_item(db, p.user_id, **body.model_dump()))


@router.get("/items/mine")
def items_mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.my_items(db, p.user_id)


@router.post("/items/{item_id}/approve")
def approve(item_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.item_dict(svc.approve_draft(db, item_id, p.user_id))


@router.delete("/items/{item_id}")
def withdraw(item_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.item_dict(svc.withdraw(db, item_id, p.user_id))


@router.get("/loops/mine")
def loops_mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.my_loops(db, p.user_id)


@router.get("/loops/{loop_id}")
def loop(loop_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.loop_view(db, loop_id, p.user_id)


@router.post("/loops/{loop_id}/respond")
def respond(loop_id: str, body: AnswerIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return svc.respond(db, loop_id, p.user_id, body.accept)


@router.post("/legs/{leg_id}/confirm")
def confirm(leg_id: str, body: LegIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.confirm_leg(db, leg_id, p.user_id, body.status, body.note)


@router.get("/review")
def review_queue(p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> list[dict]:
    return staffaudit.audited(db, p, "favorloops.review_queue", svc.review_queue(db), ("favorloops_queue", None))


@router.post("/review/{item_id}")
def review(item_id: str, body: ReviewIn, p: Principal = Depends(require_moderator), db: Session = Depends(get_db)) -> dict:
    return staffaudit.audited(db, p, "favorloops.review", svc.item_dict(svc.review(db, item_id, p.user_id, body.approve)),
                              ("favorloops_item", item_id))


@router.post("/run")
def run(_: Principal = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    return {"loop_ids": svc.find_loops(db)}
