from __future__ import annotations

import os
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import Conflict, NotFound
from agora.core.groups import is_member
from agora.core.ids import utcnow

from . import service
from .models import Objection, Rulebook


def _flag() -> None:
    if os.environ.get("AGORA_FLAG_RULEBOOKS", "0") != "1":
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(prefix="/rulebooks", tags=["rulebooks"], dependencies=[Depends(_flag)])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class ProposeIn(BaseModel):
    template: str
    params: dict = Field(default_factory=dict)


class ObjectIn(BaseModel):
    reason: str = Field(min_length=1, max_length=4000)


def _member(db: Session, group_id: str, p: Principal) -> None:
    if not is_member(db, group_id, p.user_id):
        raise NotFound("group not found")


@router.get("/templates")
def templates(p: Me) -> dict:
    return {"templates": service.TEMPLATES, "exit_rules": service.EXIT_RULES, "statement": service.STATEMENT}


@router.get("/groups/{group_id}")
def group_rulebooks(group_id: str, p: Me, db: DB) -> dict:
    _member(db, group_id, p)
    rows = db.execute(select(Rulebook).where(Rulebook.group_id == group_id).order_by(Rulebook.version)).scalars()
    act = service.active(db, group_id)
    return {"active": service.to_dict(act) if act else None, "history": [service.to_dict(r) for r in rows],
            "statement": service.STATEMENT}


@router.post("/groups/{group_id}/propose")
def propose(group_id: str, body: ProposeIn, p: Human, db: DB) -> dict:
    """Adoption and amendment both go through a group vote (governance)."""
    _member(db, group_id, p)
    try:
        rb = service.propose(db, group_id, p.user_id, body.template, body.params)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return service.to_dict(rb)


@router.get("/groups/{group_id}/preview")
def preview(group_id: str, p: Me, db: DB, subject_id: str | None = None) -> dict:
    _member(db, group_id, p)
    d = service.default_owners(db, group_id, subject_id)
    if d is None:
        raise NotFound("this group has no active rulebook")
    return d


@router.post("/titles/{title_id}/object")
def object_to_defaults(title_id: str, body: ObjectIn, p: Human, db: DB) -> dict:
    """Any group member may object to rulebook-computed defaults within the window; this disputes the title."""
    from agora.modules.ipregistry import api as ip_api

    t = ip_api.get_title(db, title_id)
    if t is None or not t.get("group_id") or not is_member(db, t["group_id"], p.user_id):
        raise NotFound("title not found")
    rb = t.get("rulebook") or {}
    if not rb.get("objection_until"):
        raise Conflict("this title's owners were not set by a rulebook")
    if utcnow() > datetime.fromisoformat(rb["objection_until"]):
        raise Conflict("the objection window has closed; open a dispute instead")
    db.add(Objection(group_id=t["group_id"], title_id=title_id, user_id=p.user_id, reason=body.reason))
    db.flush()
    return ip_api.dispute_title(db, title_id, p.user_id, f"Objection to rulebook defaults: {body.reason}")
