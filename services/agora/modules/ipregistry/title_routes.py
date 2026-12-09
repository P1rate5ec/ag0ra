"""Routes for Titles, Terms and the Trail (included by router.py under /ipregistry). Flag: AGORA_FLAG_IP_TITLES."""
from __future__ import annotations

import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound
from agora.core.groups import is_member
from agora.modules.tripwire.api import exports_open

from . import terms as T
from . import titles as TT
from . import trail as TR
from .models import IPTitle


def _flag() -> None:
    if os.environ.get("AGORA_FLAG_IP_TITLES", "0") != "1":
        raise HTTPException(status_code=404, detail="feature not enabled")


router = APIRouter(dependencies=[Depends(_flag)])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class OwnerIn(BaseModel):
    user_id: str | None = None
    name: str = Field(default="", max_length=200)
    share_bps: int
    basis: str = Field(default="", max_length=300)


class TitleIn(BaseModel):
    item_kind: str
    title: str = Field(min_length=1, max_length=300)
    sha256: str = Field(min_length=64, max_length=64)
    owners: list[OwnerIn] | None = None
    group_id: str | None = None
    contributor_ids: list[str] = Field(default_factory=list, max_length=200)
    ownership_basis: str = Field(default="", max_length=2000)
    ledger_subject_id: str | None = None
    vault_entry_ids: list[str] = Field(default_factory=list, max_length=200)
    visibility: str = "private"


class EdgeIn(BaseModel):
    parent_title_id: str | None = None
    external: dict | None = None
    licence: str | None = None
    evidence: list[str] = Field(default_factory=list, max_length=50)
    consent_ref: str | None = Field(default=None, max_length=300)


class TermsIn(BaseModel):
    licence_key: str
    field_of_use: str | None = Field(default=None, max_length=300)
    expires_on: str | None = None
    custom_text: str | None = Field(default=None, max_length=50000)
    declared: dict | None = None


class DisputeIn(BaseModel):
    statement: str = Field(min_length=1, max_length=4000)


def _viewable(db: Session, title_id: str, p: Principal) -> IPTitle:
    t = db.get(IPTitle, title_id)
    if t is None or not TT.can_view(db, t, p.user_id):
        raise NotFound("title not found")
    return t


def _owned(db: Session, title_id: str, p: Principal) -> IPTitle:
    t = _viewable(db, title_id, p)
    if not TT.is_owner(t, p.user_id):
        raise Forbidden("only the title's owners can do this")
    return t


def _bad(exc: Exception) -> HTTPException:
    return Forbidden(str(exc)) if isinstance(exc, PermissionError) else HTTPException(status_code=422, detail=str(exc))


@router.get("/licences")
def licences(p: Me) -> dict:
    return {"licences": T.LICENCE_CATALOGUE, "note": "Plain summaries, not legal advice. Agora does not say which "
                                                     "licence you should choose."}


@router.post("/titles")
def create_title(body: TitleIn, p: Human, db: DB) -> dict:
    meta = {"contributor_ids": body.contributor_ids, "ownership_basis": body.ownership_basis,
            "vault_entry_ids": body.vault_entry_ids, "visibility": body.visibility if body.visibility == "public" else "private"}
    if body.ledger_subject_id:
        meta["ledger_subject_id"] = body.ledger_subject_id
    try:
        t = TT.create_title(db, p.user_id, body.item_kind, body.title, body.sha256,
                            [o.model_dump() for o in body.owners] if body.owners is not None else None, body.group_id, meta)
    except (ValueError, PermissionError) as exc:
        raise _bad(exc) from exc
    return TT.title_dict(db, t)


@router.get("/titles/{title_id}")
def get_title(title_id: str, p: Me, db: DB) -> dict:
    return TT.title_dict(db, _viewable(db, title_id, p))


@router.post("/titles/{title_id}/cosign")
def cosign(title_id: str, p: Human, db: DB) -> dict:
    try:
        return TT.title_dict(db, TT.cosign(db, _viewable(db, title_id, p), p.user_id))
    except PermissionError as exc:
        raise Forbidden(str(exc)) from exc


@router.post("/titles/{title_id}/dispute")
def dispute(title_id: str, body: DisputeIn, p: Human, db: DB) -> dict:
    t = _viewable(db, title_id, p)
    if not (TT.is_owner(t, p.user_id) or p.user_id in TT.required_cosigners(t)
            or (t.group_id and is_member(db, t.group_id, p.user_id))):
        raise Forbidden("only owners, contributors or group members can dispute")
    return TT.title_dict(db, TT.dispute(db, t, p.user_id, body.statement))


@router.post("/titles/{title_id}/derived-from")
def add_edge(title_id: str, body: EdgeIn, p: Human, db: DB) -> dict:
    t = _owned(db, title_id, p)
    if body.parent_title_id and db.get(IPTitle, body.parent_title_id) is not None \
            and not TT.can_view(db, db.get(IPTitle, body.parent_title_id), p.user_id):  # type: ignore[arg-type]
        raise NotFound("parent title not found")
    try:
        e = TT.add_edge(db, t, p.user_id, body.parent_title_id, body.external, body.licence, body.evidence, body.consent_ref)
    except ValueError as exc:
        raise _bad(exc) from exc
    return TT.edge_dict(e)


@router.post("/titles/{title_id}/terms")
def attach_terms(title_id: str, body: TermsIn, p: Human, db: DB) -> dict:
    t = _owned(db, title_id, p)
    try:
        r = TT.attach_terms(db, t, p.user_id, body.licence_key, body.field_of_use, body.expires_on, body.custom_text,
                            body.declared)
    except ValueError as exc:
        raise _bad(exc) from exc
    return TT.terms_dict(r) or {}


@router.get("/titles/{title_id}/history")
def history(title_id: str, p: Me, db: DB) -> dict:
    _viewable(db, title_id, p)
    return {"history": TT.history(db, title_id), "statement": TT.TITLE_STATEMENT}


@router.get("/items/{item_id}/trail")
def trail(item_id: str, p: Me, db: DB) -> dict:
    _viewable_any(db, item_id, p)
    return {"trail": TR.trail_for(db, item_id), "statement": TR.TRAIL_STATEMENT}


@router.get("/items/{item_id}/trail/export", dependencies=[Depends(exports_open)])
def trail_export(item_id: str, p: Me, db: DB) -> dict:
    _viewable_any(db, item_id, p)
    return TR.export_trail(db, item_id)


def _viewable_any(db: Session, item_id: str, p: Principal) -> None:
    if db.get(IPTitle, item_id) is not None:
        _viewable(db, item_id, p)
        return
    from . import service
    from .models import IPRecord

    rec = db.get(IPRecord, item_id)
    if rec is None or not service.can_view(db, rec, p.user_id):
        raise NotFound("item not found")
