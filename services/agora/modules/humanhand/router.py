from __future__ import annotations

import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound
from agora.modules.tripwire.api import exports_open

from . import exports, service
from .models import HHEntry, HHRecord


def _flag() -> None:
    if os.environ.get("AGORA_FLAG_HUMANHAND", "0") != "1":
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(prefix="/humanhand", tags=["humanhand"], dependencies=[Depends(_flag)])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class RecordIn(BaseModel):
    item_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=300)
    group_id: str | None = None


class EvidenceIn(BaseModel):
    type: str
    ref: str = Field(default="", max_length=200)
    sha256: str | None = None


class EntryIn(BaseModel):
    category: str
    user_id: str | None = None
    happened_at: str = Field(min_length=4, max_length=32)
    summary: str = Field(default="", max_length=2000)
    evidence: list[EvidenceIn] = Field(default_factory=list, max_length=50)


class AIUseIn(BaseModel):
    agent_or_model: str = Field(min_length=1, max_length=200)
    tasks: list[str] = Field(default_factory=list, max_length=30)


def _422(exc: Exception) -> HTTPException:
    return Forbidden(str(exc)) if isinstance(exc, PermissionError) else HTTPException(status_code=422, detail=str(exc))


def _view(db: Session, record_id: str, p: Principal) -> HHRecord:
    r = db.get(HHRecord, record_id)
    if r is None or not service.can_view(db, r, p.user_id):
        raise NotFound("record not found")
    return r


def _edit(db: Session, record_id: str, p: Principal) -> HHRecord:
    r = _view(db, record_id, p)
    if not service.can_edit(db, r, p.user_id):
        raise Forbidden("only the record's creator or group members can edit it")
    return r


@router.get("/categories")
def categories(p: Me) -> dict:
    return {"categories": service.CATEGORIES, "evidence_types": service.EVIDENCE_TYPES, "statement": service.STATEMENT}


@router.post("/records")
def create(body: RecordIn, p: Human, db: DB) -> dict:
    try:
        return service.record_dict(db, service.create(db, p.user_id, body.item_id, body.title, body.group_id))
    except PermissionError as exc:
        raise _422(exc) from exc


@router.get("/records")
def mine(p: Me, db: DB) -> dict:
    ids = set(db.execute(select(HHEntry.record_id).where(HHEntry.user_id == p.user_id)).scalars())
    rows = db.execute(select(HHRecord).where((HHRecord.created_by == p.user_id) | HHRecord.id.in_(ids))).scalars()
    return {"records": [service.record_dict(db, r) for r in rows], "statement": service.STATEMENT}


@router.get("/records/{record_id}")
def get(record_id: str, p: Me, db: DB) -> dict:
    return service.record_dict(db, _view(db, record_id, p))


@router.post("/records/{record_id}/entries")
def add_entry(record_id: str, body: EntryIn, p: Human, db: DB) -> dict:
    """Entries naming someone else stay unconfirmed until that person confirms them."""
    r = _edit(db, record_id, p)
    try:
        e = service.add_entry(db, r, p.user_id, body.category, body.user_id or p.user_id, body.happened_at,
                              body.summary, [x.model_dump() for x in body.evidence])
    except (ValueError, PermissionError) as exc:
        raise _422(exc) from exc
    return service.entry_dict(db, e)


@router.post("/entries/{entry_id}/confirm")
def confirm(entry_id: str, p: Human, db: DB) -> dict:
    e = db.get(HHEntry, entry_id)
    if e is None or e.user_id != p.user_id:
        raise NotFound("entry not found")
    try:
        return service.entry_dict(db, service.confirm(db, e, p.user_id))
    except (ValueError, PermissionError) as exc:
        raise _422(exc) from exc


@router.post("/records/{record_id}/ai-uses")
def add_ai_use(record_id: str, body: AIUseIn, p: Human, db: DB) -> dict:
    r = _edit(db, record_id, p)
    try:
        return service.ai_dict(service.add_ai_use(db, r, p.user_id, body.agent_or_model, body.tasks))
    except ValueError as exc:
        raise _422(exc) from exc


@router.post("/records/{record_id}/ai-uses/import")
def import_audit(record_id: str, p: Human, db: DB) -> dict:
    r = _edit(db, record_id, p)
    try:
        rows = service.import_agent_audit(db, r, p.user_id)
    except ValueError as exc:
        raise _422(exc) from exc
    return {"imported": [service.ai_dict(a) for a in rows]}


@router.post("/records/{record_id}/seal")
def seal(record_id: str, p: Human, db: DB) -> dict:
    r = _edit(db, record_id, p)
    try:
        return service.record_dict(db, service.seal(db, r, p.user_id))
    except ValueError as exc:
        raise _422(exc) from exc


@router.get("/records/{record_id}/export/journal", dependencies=[Depends(exports_open)])
def export_journal(record_id: str, p: Me, db: DB) -> dict:
    return exports.journal_statement(db, _view(db, record_id, p))


@router.get("/records/{record_id}/export/inventorship", dependencies=[Depends(exports_open)])
def export_inventorship(record_id: str, p: Human, db: DB) -> dict:
    r = _view(db, record_id, p)
    if not service.can_edit(db, r, p.user_id) and not any(e.user_id == p.user_id for e in service.entries(db, r.id)):
        raise Forbidden("only the creator, group members or named contributors can export")
    return exports.inventorship_bundle(db, r)
