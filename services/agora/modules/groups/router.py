from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import groups as core
from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db
from agora.core.models import Group

from . import discovery
from . import service as svc
from .models import GroupInvite
from .routes_join import sub as _join_routes

router = APIRouter(prefix="/groups", tags=["groups"])


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    kind: str = Field(default="study", max_length=32)
    ai_policy: str = "humans_only"
    confirm_post: bool = False  # same separate opt-in as PUT /{id}/ai-policy
    member_ids: list[str] = Field(default_factory=list, max_length=49)
    max_members: int | None = None
    visibility: Literal["private", "public"] = "private"  # public = listed in the directory; join still needs approval


class GroupPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    max_members: int | None = None
    visibility: Literal["private", "public"] | None = None


class UserRef(BaseModel):
    user_id: str


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=500)


class RoleIn(BaseModel):
    role: str


class PolicyIn(BaseModel):
    ai_policy: str
    # AI posting is a separate, explicit opt-in on top of AI reading.
    confirm_post: bool = False


# Invite links, previews, states, bans and the directory: literal paths first, before `/{group_id}`.
router.include_router(_join_routes)


def _admin(db: Session, group_id: str, p: Principal) -> None:
    core.require_group_admin(db, group_id, p.user_id)


def _require_post_opt_in(ai_policy: str, confirm_post: bool) -> None:
    if ai_policy == "post" and not confirm_post:
        raise HTTPException(status_code=422, detail="allowing AI posting needs confirm_post=true (it is a separate opt-in)")


@router.post("", status_code=201)
def create(body: GroupIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    _require_post_opt_in(body.ai_policy, body.confirm_post)
    if body.visibility == "public" and body.kind in discovery.UNLISTABLE_KINDS:
        raise HTTPException(status_code=400, detail="this kind of group cannot be public")
    g = svc.create_group(db, p.user_id, body.name, body.description, body.kind, body.ai_policy, body.member_ids, body.max_members)
    if body.visibility != "private":
        discovery.set_visibility(g, body.visibility)
    return svc.describe(db, g, p.user_id)


@router.get("")
def list_mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return [svc.describe(db, g, p.user_id) for g in core.groups_of(db, p.user_id) if g.status != "archived"]


@router.get("/invites/mine")
def my_invites(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.execute(select(GroupInvite).where(GroupInvite.user_id == p.user_id, GroupInvite.status == "pending")).scalars().all()
    out = []
    for i in rows:
        g = db.get(Group, i.group_id)
        if g and g.status != "archived":
            out.append({"id": i.id, "group_id": g.id, "group_name": g.name, "invited_by": i.invited_by})
    return out


@router.post("/invites/{invite_id}/accept")
def accept_invite(invite_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    inv = svc.accept_invite(db, invite_id, p.user_id)
    return {"status": inv.status, "group_id": inv.group_id}


@router.post("/invites/{invite_id}/decline")
def decline_invite(invite_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    return {"status": svc.decline_invite(db, invite_id, p.user_id).status}


@router.get("/{group_id}")
def get_one(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    core.require_member(db, group_id, p.user_id)
    return svc.describe(db, core.get_group(db, group_id), p.user_id)


@router.patch("/{group_id}")
def update(group_id: str, body: GroupPatch, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    _admin(db, group_id, p)
    g = svc.update_group(db, svc.active_group(db, group_id), body.name, body.description, body.max_members,
                         body.visibility)
    return svc.describe(db, g, p.user_id)


@router.get("/{group_id}/members")
def members(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    core.require_member(db, group_id, p.user_id)
    return svc.list_members(db, group_id, viewer_id=p.user_id)


@router.post("/{group_id}/invites", status_code=201)
def invite(group_id: str, body: UserRef, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    core.require_member(db, group_id, p.user_id)
    inv = svc.invite(db, core.get_group(db, group_id), p.user_id, body.user_id)
    return {"id": inv.id, "status": inv.status}


@router.delete("/{group_id}/invites/{invite_id}")
def revoke_invite(group_id: str, invite_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    _admin(db, group_id, p)
    return {"status": svc.revoke_invite(db, group_id, invite_id).status}


@router.post("/{group_id}/join-requests", status_code=201)
def request_join(group_id: str, body: NoteIn, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    req = svc.request_join(db, group_id, p.user_id, body.note)
    return {"id": req.id, "status": req.status}


@router.get("/{group_id}/join-requests")
def join_requests(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    _admin(db, group_id, p)
    return svc.list_join_requests(db, group_id)


@router.post("/{group_id}/join-requests/{request_id}/approve")
def approve(group_id: str, request_id: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)):
    _admin(db, group_id, p)
    return {"status": svc.decide_join(db, group_id, request_id, p.user_id, True).status}


@router.post("/{group_id}/join-requests/{request_id}/decline")
def decline(group_id: str, request_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    _admin(db, group_id, p)
    return {"status": svc.decide_join(db, group_id, request_id, p.user_id, False).status}


@router.post("/{group_id}/leave")
def leave(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    svc.leave(db, core.get_group(db, group_id), p.user_id)
    return {"status": "left"}


@router.delete("/{group_id}/members/{user_id}")
def remove_member(group_id: str, user_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    _admin(db, group_id, p)
    svc.remove(db, core.get_group(db, group_id), p.user_id, user_id)
    return {"status": "removed"}


@router.put("/{group_id}/members/{user_id}/role")
def set_role(group_id: str, user_id: str, body: RoleIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    _admin(db, group_id, p)
    m = svc.change_role(db, core.get_group(db, group_id), user_id, body.role, actor_id=p.user_id)
    return {"user_id": user_id, "role": m.role}


@router.put("/{group_id}/ai-policy")
def set_policy(group_id: str, body: PolicyIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    _admin(db, group_id, p)
    _require_post_opt_in(body.ai_policy, body.confirm_post)
    g = svc.set_ai_policy(db, svc.active_group(db, group_id), body.ai_policy)
    return svc.describe(db, g, p.user_id)


@router.post("/{group_id}/archive")
def archive(group_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)):
    _admin(db, group_id, p)
    return svc.describe(db, svc.archive(db, core.get_group(db, group_id)), p.user_id)


__all__ = ["router"]
