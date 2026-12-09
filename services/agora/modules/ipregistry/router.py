from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound
from agora.core.groups import is_member
from agora.modules.tripwire.api import exports_open

from . import service
from .models import IPRecord

router = APIRouter(prefix="/ipregistry", tags=["ipregistry"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class ContributorIn(BaseModel):
    user_id: str | None = None
    name: str = Field(default="", max_length=200)
    roles: list[str] = Field(default_factory=list)
    ledger_contribution_ids: list[str] = Field(default_factory=list)


class RecordIn(BaseModel):
    kind: str
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=20000)
    sha256: str = Field(min_length=64, max_length=64)
    license: str
    license_text: str | None = Field(default=None, max_length=50000)
    contributors: list[ContributorIn] = Field(default_factory=list)
    visibility: str = "private"
    group_id: str | None = None
    ledger_subject_kind: str | None = None
    ledger_subject_id: str | None = None


class VisibilityIn(BaseModel):
    visibility: str
    group_id: str | None = None


def _viewable(db: Session, record_id: str, p: Principal) -> IPRecord:
    rec = db.get(IPRecord, record_id)
    if rec is None or not service.can_view(db, rec, p.user_id):
        raise NotFound("record not found")
    return rec


@router.post("/records")
def create_record(body: RecordIn, p: Human, db: DB) -> dict:
    meta = {k: v for k, v in {"ledger_subject_kind": body.ledger_subject_kind,
                              "ledger_subject_id": body.ledger_subject_id}.items() if v}
    try:
        rec = service.register(db, p.user_id, body.kind, body.title, body.sha256, body.license,
                               [c.model_dump() for c in body.contributors], meta, description=body.description,
                               visibility=body.visibility, group_id=body.group_id, license_text=body.license_text)
    except PermissionError as exc:
        raise Forbidden(str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return service.to_dict(db, rec, include_ledger=True)


@router.get("/records")
def my_records(p: Me, db: DB) -> dict:
    rows = db.execute(select(IPRecord).where(IPRecord.owner_id == p.user_id)
                      .order_by(IPRecord.created_at.desc())).scalars()
    return {"statement": service.STATEMENT, "records": [service.to_dict(db, r) for r in rows]}


@router.get("/public")
def public_records(p: Me, db: DB, limit: int = 50) -> dict:
    rows = db.execute(select(IPRecord).where(IPRecord.visibility == "public")
                      .order_by(IPRecord.created_at.desc()).limit(min(max(limit, 1), 200))).scalars()
    return {"statement": service.STATEMENT, "records": [service.to_dict(db, r) for r in rows]}


@router.get("/groups/{group_id}")
def group_records(group_id: str, p: Me, db: DB) -> dict:
    if not is_member(db, group_id, p.user_id):
        raise NotFound("group not found")
    rows = db.execute(select(IPRecord).where(IPRecord.group_id == group_id,
                                             or_(IPRecord.visibility == "group", IPRecord.visibility == "public"))).scalars()
    return {"statement": service.STATEMENT, "records": [service.to_dict(db, r) for r in rows]}


@router.get("/records/{record_id}")
def get_record(record_id: str, p: Me, db: DB) -> dict:
    return service.to_dict(db, _viewable(db, record_id, p), include_ledger=True)


@router.patch("/records/{record_id}/visibility")
def set_visibility(record_id: str, body: VisibilityIn, p: Human, db: DB) -> dict:
    rec = db.get(IPRecord, record_id)
    if rec is None or rec.owner_id != p.user_id:
        raise NotFound("record not found")
    if body.visibility not in service.VISIBILITY:
        raise HTTPException(status_code=422, detail="visibility must be private, group or public")
    gid = body.group_id or rec.group_id
    if body.visibility == "group" and (not gid or not is_member(db, gid, p.user_id)):
        raise Forbidden("group visibility needs a group you belong to")
    rec.visibility, rec.group_id = body.visibility, gid
    db.flush()
    return service.to_dict(db, rec)


@router.get("/records/{record_id}/export", dependencies=[Depends(exports_open)])
def export_record(record_id: str, p: Me, db: DB) -> dict:
    """Record bundle (JSON + seal proof) for a patent attorney. Owner and listed contributors only."""
    rec = _viewable(db, record_id, p)
    if p.user_id != rec.owner_id and not any(c.get("user_id") == p.user_id for c in rec.contributors or []):
        raise Forbidden("only the owner and contributors can export")
    return service.export_bundle(db, rec)


from . import title_routes as _title_routes  # Titles / Terms / Trail (feature-flagged)

router.include_router(_title_routes.router)
