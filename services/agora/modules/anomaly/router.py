from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_admin, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import service
from .models import AnomalyEntry, AnomalyMatch

router = APIRouter(prefix="/anomaly", tags=["anomaly"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class EntryIn(BaseModel):
    system: str = Field(default="", max_length=300)
    method: str = Field(default="", max_length=300)
    conditions: str = Field(default="", max_length=2000)
    expected: str = Field(default="", max_length=2000)
    observed: str = Field(default="", max_length=2000)
    magnitude: str = Field(default="", max_length=200)
    direction: str = Field(default="", max_length=100)
    free_text: str = Field(default="", max_length=10000)
    group_id: str | None = None
    mode: Literal["server", "hash_only"] = "server"
    vector: list[float] | None = None  # hash_only: client-side embedding of the normalised descriptor
    tags: list[str] = Field(default_factory=list, max_length=20)
    sha256: str | None = None  # hash_only: client's hash of the entry


class ConsentIn(BaseModel):
    consent: bool


def _entry(db: Session, entry_id: str, p: Principal) -> AnomalyEntry:
    e = db.get(AnomalyEntry, entry_id)
    if e is None or e.status != "active" or not service.can_view(db, e, p.user_id):
        raise NotFound("entry not found")
    return e


def _match(db: Session, match_id: str, p: Principal) -> AnomalyMatch:
    m = db.get(AnomalyMatch, match_id)
    if m is None or p.user_id not in (m.user_a, m.user_b):
        raise NotFound("match not found")
    return m


@router.post("/entries", status_code=201)
def create_entry(body: EntryIn, p: Human, db: DB) -> dict:
    try:
        e = service.create(db, p.user_id, body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # same answer whether or not a match was found: never tell the author in this response
    return service.entry_dict(db, e)


@router.get("/entries")
def my_entries(p: Me, db: DB) -> list[dict]:
    from agora.core.groups import groups_of

    gids = [g.id for g in groups_of(db, p.user_id)]
    rows = db.execute(select(AnomalyEntry).where(AnomalyEntry.status == "active", or_(
        AnomalyEntry.creator_id == p.user_id, AnomalyEntry.group_id.in_(gids)))).scalars()
    return [service.entry_dict(db, e) for e in rows]


@router.get("/entries/{entry_id}")
def get_entry(entry_id: str, p: Me, db: DB) -> dict:
    return service.entry_dict(db, _entry(db, entry_id, p))


@router.delete("/entries/{entry_id}")
def delete_entry(entry_id: str, p: Human, db: DB) -> dict:
    e = _entry(db, entry_id, p)
    if e.creator_id != p.user_id:
        raise HTTPException(status_code=403, detail="only the person who logged it can delete it")
    service.delete(db, e)
    return {"ok": True}


@router.get("/matches")
def my_matches(p: Me, db: DB) -> list[dict]:
    rows = db.execute(select(AnomalyMatch).where(or_(AnomalyMatch.user_a == p.user_id, AnomalyMatch.user_b == p.user_id))).scalars()
    return [service.match_dict(db, m, p.user_id) for m in rows]


@router.post("/matches/{match_id}/consent")
def consent(match_id: str, body: ConsentIn, p: Human, db: DB) -> dict:
    m = _match(db, match_id, p)
    try:
        service.consent(db, m, p.user_id, body.consent)
    except LookupError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc
    return service.match_dict(db, m, p.user_id)


@router.post("/matches/{match_id}/connect-data")
def connect_data(match_id: str, p: Human, db: DB) -> dict:
    """Reveals the other user's id (for the connect request) only after mutual consent."""
    try:
        return service.connect_data(_match(db, match_id, p), p.user_id)
    except LookupError as exc:
        raise HTTPException(status_code=409, detail="both sides must consent first") from exc


@router.post("/jobs/find-matches")
def run_job(_: Annotated[Principal, Depends(require_admin)], db: DB) -> dict:
    return {"new_matches": service.find_matches(db)}
