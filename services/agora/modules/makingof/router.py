"""The Making Of routes. Group members only; AI agents cannot create, approve or publish (require_human)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db

from . import service
from .models import MakingofOptIn, MakingofStory

router = APIRouter(prefix="/makingof", tags=["makingof"])


class StoryIn(BaseModel):
    group_id: str
    manuscript_id: str | None = None
    subject_id: str | None = None


class ClaimsIn(BaseModel):
    claims: list[dict[str, Any]]


class OptIn(BaseModel):
    group_id: str
    item_kind: str
    item_id: str


@router.post("/stories", status_code=201)
def create(body: StoryIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    st = service.create(db, p.user_id, body.group_id, body.manuscript_id, body.subject_id)
    return service.view(db, st, p.user_id)


@router.get("/stories")
def list_stories(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    groups.require_member(db, group_id, p.user_id)
    rows = db.execute(select(MakingofStory).where(MakingofStory.group_id == group_id)).scalars()
    return [service.view(db, s, p.user_id) for s in rows]


@router.get("/stories/{story_id}")
def get_story(story_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return service.view(db, service._get(db, story_id, p.user_id), p.user_id)


@router.get("/stories/{story_id}/timeline")
def export_timeline(story_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Plain timeline export (the cheap first version): evidence only, no narrative."""
    return service._get(db, story_id, p.user_id).timeline


@router.put("/stories/{story_id}/claims")
def edit(story_id: str, body: ClaimsIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    # editing uses refs as timeline ids; accept display refs (T3) too
    st = service._get(db, story_id, p.user_id)
    by_ref = {i["ref"]: i["id"] for i in st.timeline}
    claims = [{"text": c.get("text", ""), "refs": [by_ref.get(r, r) for r in c.get("refs", [])]} for c in body.claims]
    return service.view(db, service.edit(db, story_id, p.user_id, claims), p.user_id)


@router.post("/stories/{story_id}/redraft")
def redraft(story_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return service.view(db, service.redraft(db, story_id, p.user_id), p.user_id)


@router.post("/stories/{story_id}/approve")
def approve(story_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return service.view(db, service.approve(db, story_id, p.user_id), p.user_id)


@router.post("/stories/{story_id}/publish")
def publish(story_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return service.view(db, service.publish(db, story_id, p.user_id), p.user_id)


@router.post("/stories/{story_id}/keep-private")
def keep_private(story_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return service.view(db, service.keep_private(db, story_id, p.user_id), p.user_id)


@router.put("/optins")
def opt_in(body: OptIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    r = service.opt_in(db, p.user_id, body.group_id, body.item_kind, body.item_id)
    return {"id": r.id, "item_kind": r.item_kind, "item_id": r.item_id, "group_id": r.group_id}


@router.post("/optins/revoke")
def opt_out(body: OptIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return {"removed": service.opt_out(db, p.user_id, body.group_id, body.item_kind, body.item_id)}


@router.get("/optins")
def my_optins(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.execute(select(MakingofOptIn).where(MakingofOptIn.owner_id == p.user_id)).scalars()
    return [{"item_kind": r.item_kind, "item_id": r.item_id, "group_id": r.group_id} for r in rows]
