from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.modules.tripwire.api import exports_open

from . import service as svc
from .models import Assist

router = APIRouter(prefix="/assists", tags=["assists"])


class GiveIn(BaseModel):
    receiver_id: str
    text: str = Field(max_length=2000)
    context_kind: str | None = None
    context_id: str | None = Field(default=None, max_length=200)
    link: str | None = Field(default=None, max_length=500)


class RespondIn(BaseModel):
    accept: bool
    visible: bool = True


class VisibleIn(BaseModel):
    visible: bool


@router.post("")
def give(body: GiveIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return svc.give(db, p.user_id, body.receiver_id, body.text, body.context_kind, body.context_id, body.link)


@router.get("/received")
def received(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(Assist).where(Assist.receiver_id == p.user_id).order_by(Assist.created_at.desc())).scalars()
    return [svc.to_dict(r) for r in rows]


@router.get("/given")
def given(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(Assist).where(Assist.giver_id == p.user_id).order_by(Assist.created_at.desc())).scalars()
    return [svc.to_dict(r) for r in rows]


@router.get("/me/export", dependencies=[Depends(exports_open)])
def export_me(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return svc.export_user_data(db, p.user_id)


@router.get("/user/{user_id}")
def profile_summary(user_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    if svc._blocked(db, p.user_id, user_id):
        raise NotFound("user not found")
    return svc.summary_for(db, user_id)


@router.post("/{assist_id}/respond")
def respond(assist_id: str, body: RespondIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.respond(db, assist_id, p.user_id, body.accept, body.visible)


@router.post("/{assist_id}/visibility")
def visibility(assist_id: str, body: VisibleIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.set_visible(db, assist_id, p.user_id, body.visible)


@router.get("/{assist_id}/verify")
def verify(assist_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    a = db.get(Assist, assist_id)
    allowed = a is not None and (p.user_id in (a.giver_id, a.receiver_id) or (a.status == "accepted" and a.visible))
    if not allowed:
        raise NotFound("assist not found")
    return svc.verify(db, assist_id)
