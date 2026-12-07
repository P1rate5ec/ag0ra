"""HTTP routes, mounted under /v1/matching."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db

from . import collision, service

router = APIRouter(prefix="/matching", tags=["matching"])

DB = Annotated[Session, Depends(get_db)]
Human = Annotated[Principal, Depends(require_human)]
Anyone = Annotated[Principal, Depends(get_principal)]


@router.get("/suggestions")
def get_suggestions(
    p: Anyone, db: DB, limit: Annotated[int, Query(ge=1, le=50)] = 10
) -> dict:
    return {"items": service.suggestions(db, p.user_id, limit=limit)}


@router.post("/suggestions/{user_id}/save")
def save_suggestion(user_id: str, p: Human, db: DB) -> dict:
    service.save(db, p.user_id, user_id)
    return {"ok": True}


@router.post("/suggestions/{user_id}/skip")
def skip_suggestion(user_id: str, p: Human, db: DB) -> dict:
    service.skip(db, p.user_id, user_id)
    return {"ok": True}


@router.get("/saved")
def get_saved(p: Anyone, db: DB) -> dict:
    return {"items": service.saved_list(db, p.user_id)}


@router.post("/collision/opt-in")
def collision_opt_in(p: Human, db: DB) -> dict:
    return collision.set_opt_in(db, p.user_id, True)


@router.post("/collision/opt-out")
def collision_opt_out(p: Human, db: DB) -> dict:
    return collision.set_opt_in(db, p.user_id, False)


@router.get("/collision/current")
def collision_current(p: Anyone, db: DB) -> dict:
    return collision.current(db, p.user_id)
