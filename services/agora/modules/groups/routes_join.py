"""Invite links, join previews, membership states, bans and the public group directory (Kimi M10, plan Phase 2
items 5 and 6). Included by router.py BEFORE its `/{group_id}` routes so the literal paths win."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core import groups as core
from agora.core.auth import Principal, get_principal, require_human, require_member_human
from agora.core.db import get_db

from . import discovery, links, states
from . import service as svc

sub = APIRouter()


class LinkIn(BaseModel):
    max_uses: int = Field(default=1, ge=1, le=links.MAX_USES_LIMIT)
    expires_in_hours: int = Field(default=links.DEFAULT_HOURS, ge=links.MIN_HOURS, le=links.MAX_HOURS)


class BanIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)


@sub.get("/explore")
def explore(q: str = Query("", max_length=200), limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0, le=1000),
            p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    """Public groups only. Private groups are reached through an invite."""
    return discovery.explore(db, p.user_id, q, limit, offset)


@sub.get("/memberships/mine")
def my_memberships(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return states.my_states(db, p.user_id)


@sub.get("/links/{token}")
def link_preview(token: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return links.preview(db, token, p.user_id)


@sub.post("/links/{token}/accept")
def link_accept(token: str, p: Principal = Depends(require_member_human), db: Session = Depends(get_db)) -> dict:
    return links.accept(db, token, p.user_id)


@sub.get("/{group_id}/preview")
def group_preview(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    return discovery.group_preview(db, group_id, p.user_id)


@sub.post("/{group_id}/links", status_code=201)
def create_link(group_id: str, body: LinkIn, p: Principal = Depends(require_member_human),
                db: Session = Depends(get_db)) -> dict:
    core.require_group_admin(db, group_id, p.user_id)
    link = links.create_link(db, svc.active_group(db, group_id), p.user_id, body.max_uses, body.expires_in_hours)
    return links.describe_link(link)


@sub.get("/{group_id}/links")
def list_links(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    core.require_group_admin(db, group_id, p.user_id)
    return [links.describe_link(lk) for lk in links.list_links(db, group_id)]


@sub.delete("/{group_id}/links/{link_id}")
def revoke_link(group_id: str, link_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    core.require_group_admin(db, group_id, p.user_id)
    return links.describe_link(links.revoke_link(db, group_id, link_id, p.user_id))


@sub.get("/{group_id}/bans")
def list_bans(group_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    core.require_group_admin(db, group_id, p.user_id)
    return states.list_bans(db, group_id)


@sub.post("/{group_id}/bans", status_code=201)
def ban(group_id: str, body: BanIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    core.require_group_admin(db, group_id, p.user_id)
    states.ban(db, core.get_group(db, group_id), p.user_id, body.user_id)
    return {"user_id": body.user_id, "state": "banned"}


@sub.delete("/{group_id}/bans/{user_id}")
def unban(group_id: str, user_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    core.require_group_admin(db, group_id, p.user_id)
    states.unban(db, group_id, user_id)
    return {"user_id": user_id, "state": "removed"}
