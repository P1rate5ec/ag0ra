"""Admin routes for kill switches, honeytokens, hits and decoy groups. Every route needs an admin who is human."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_admin, require_human
from agora.core.db import get_db
from agora.modules.staffaudit import api as staffaudit

from . import decoys, honeytokens, switches
from .models import TripwireHit, TripwireHoneytoken

router = APIRouter(prefix="/tripwire", tags=["tripwire"])


def admin_human(p: Principal = Depends(require_admin)) -> Principal:
    return require_human(p)


class SwitchIn(BaseModel):
    on: bool
    reason: str = Field(min_length=3, max_length=500)


class MintIn(BaseModel):
    kind: Literal["agent_token", "api_key", "s3_key", "ssh_key", "webhook_secret"]
    placement: str = Field(min_length=1, max_length=200)


class DecoyIn(BaseModel):
    label: str = Field(default="", max_length=200)


@router.get("/switches")
def list_switches(db: Session = Depends(get_db), p: Principal = Depends(admin_human)) -> list[dict]:
    return switches.status(db)


@router.put("/switches/{name}")
def put_switch(name: str, body: SwitchIn, db: Session = Depends(get_db), p: Principal = Depends(admin_human)) -> dict:
    if name not in switches.SWITCHES:
        raise HTTPException(status_code=404, detail="unknown kill switch")
    switches.set_switch(db, name, body.on, body.reason, p.user_id)
    return next(s for s in switches.status(db) if s["name"] == name)


def _token_out(t: TripwireHoneytoken) -> dict:
    return {"id": t.id, "kind": t.kind, "prefix": t.prefix, "placement": t.placement, "created_by": t.created_by,
            "created_at": t.created_at, "active": t.active}


@router.post("/honeytokens", status_code=201)
def mint(body: MintIn, db: Session = Depends(get_db), p: Principal = Depends(admin_human)) -> dict:
    row, secret = honeytokens.mint(db, body.kind, body.placement, p.user_id)
    return {**_token_out(row), "secret": secret,
            "notice": "Shown once. Agora stores only a SHA-256. Place it only where described in DECEPTION.md."}


@router.get("/honeytokens")
def list_tokens(db: Session = Depends(get_db), p: Principal = Depends(admin_human)) -> list[dict]:
    rows = db.execute(select(TripwireHoneytoken).order_by(TripwireHoneytoken.created_at.desc())).scalars()
    return [_token_out(t) for t in rows]


@router.post("/honeytokens/{token_id}/retire")
def retire(token_id: str, db: Session = Depends(get_db), p: Principal = Depends(admin_human)) -> dict:
    t = db.get(TripwireHoneytoken, token_id)
    if t is None:
        raise HTTPException(status_code=404, detail="not found")
    t.active = False
    db.flush()
    return _token_out(t)


@router.get("/hits")
def list_hits(limit: int = 100, db: Session = Depends(get_db), p: Principal = Depends(admin_human)) -> list[dict]:
    rows = db.execute(select(TripwireHit).order_by(TripwireHit.created_at.desc()).limit(min(max(limit, 1), 500))).scalars()
    return staffaudit.audited(db, p, "tripwire.hits_view", [{"id": h.id, "source": h.source, "honeytoken_id": h.honeytoken_id,
        "decoy_group_id": h.decoy_group_id, "placement": h.placement, "ip_prefix": h.ip_prefix, "ip_hash": h.ip_hash,
        "path": h.path, "user_agent": h.user_agent, "actor_user_id": h.actor_user_id, "response": h.response,
        "at": h.created_at} for h in rows], ("tripwire_hits", None))


@router.put("/decoy-groups/{group_id}")
def mark_decoy(group_id: str, body: DecoyIn, db: Session = Depends(get_db), p: Principal = Depends(admin_human)) -> dict:
    row = decoys.mark(db, group_id, body.label, p.user_id)
    return {"group_id": row.group_id, "label": row.label}


@router.delete("/decoy-groups/{group_id}")
def unmark_decoy(group_id: str, db: Session = Depends(get_db), p: Principal = Depends(admin_human)) -> dict:
    return {"group_id": group_id, "removed": decoys.unmark(db, group_id, p.user_id)}
