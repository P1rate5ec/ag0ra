from __future__ import annotations

import base64
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound

from . import service
from .models import Seal
from .verify import verify_bundle

router = APIRouter(prefix="/seal", tags=["seal"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class HashSealIn(BaseModel):
    sha256: str = Field(min_length=64, max_length=64)
    kind: str = Field(default="generic", max_length=64)
    meta: dict = Field(default_factory=dict)
    release_policy: dict | None = None


class VerifyIn(BaseModel):
    sha256: str = Field(min_length=64, max_length=64)


class BundleVerifyIn(BaseModel):
    bundle: dict
    sha256: str = Field(min_length=64, max_length=64)


def _visible(db: Session, seal_id: str, p: Principal) -> Seal:
    seal = db.get(Seal, seal_id)
    if seal is None:
        raise NotFound("seal not found")
    approvers = (seal.release_policy or {}).get("approvers") or []
    if seal.owner_id != p.user_id and p.user_id not in approvers:
        raise NotFound("seal not found")
    return seal


@router.post("/hash")
def create_hash_seal(body: HashSealIn, p: Me, db: DB) -> dict:
    try:
        seal = service.seal_hash(db, p.user_id, body.sha256, body.kind, body.meta, body.release_policy)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return service.to_dict(db, seal)


@router.get("/mine")
def my_seals(p: Me, db: DB) -> list[dict]:
    rows = db.execute(select(Seal).where(Seal.owner_id == p.user_id).order_by(Seal.created_at.desc())).scalars()
    return [service.to_dict(db, s) for s in rows]


@router.get("/{seal_id}")
def get_seal(seal_id: str, p: Me, db: DB) -> dict:
    return service.to_dict(db, _visible(db, seal_id, p))


@router.post("/{seal_id}/approve")
def approve(seal_id: str, p: Human, db: DB) -> dict:
    seal = _visible(db, seal_id, p)
    try:
        service.approve(db, seal, p.user_id)
    except PermissionError as exc:
        raise Forbidden(str(exc)) from exc
    return service.to_dict(db, seal)


@router.post("/{seal_id}/verify")
def verify(seal_id: str, body: VerifyIn, p: Me, db: DB) -> dict:
    seal = _visible(db, seal_id, p)
    return {"seal_id": seal.id, "matches": body.sha256.lower() == seal.sha256}


@router.get("/{seal_id}/proof")
def proof(seal_id: str, p: Me, db: DB) -> dict:
    return service.proof_bundle(db, _visible(db, seal_id, p))


@router.get("/{seal_id}/payload")
def payload(seal_id: str, p: Me, db: DB) -> dict:
    """Server-encrypted payload (base64): the owner any time, approvers only once the release policy is met."""
    seal = _visible(db, seal_id, p)
    if seal.ciphertext is None:
        raise NotFound("no stored payload (hash-only seal)")
    if seal.owner_id != p.user_id:
        service.mark_if_released(db, seal)
        if not service.is_released(seal):
            raise Forbidden("not released yet")
    data = service.decrypt_payload(seal) or b""
    return {"seal_id": seal.id, "payload_b64": base64.b64encode(data).decode()}


@router.post("/verify-bundle")
def verify_bundle_route(body: BundleVerifyIn, p: Me) -> dict:
    """Stateless: checks a bundle against a hash without looking anything up."""
    return verify_bundle(body.bundle, sha256_hex=body.sha256)
