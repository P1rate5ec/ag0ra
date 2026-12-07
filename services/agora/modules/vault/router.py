from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound
from agora.core.ids import utcnow

from . import service
from .models import VaultAccess, VaultEntry, VaultShare

router = APIRouter(prefix="/vault", tags=["vault"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class KeyIn(BaseModel):
    public_key: str = Field(max_length=64)


class EntryIn(BaseModel):
    ciphertext: str
    nonce: str = Field(max_length=32)
    owner_wrapped_key: dict
    sha256: str = Field(min_length=64, max_length=64)
    kind: str = Field(default="idea", max_length=32)
    encrypted_meta: dict | None = None


class ShareIn(BaseModel):
    recipient_id: str
    wrapped_key: dict
    expires_at: datetime | None = None
    expires_in_hours: int | None = Field(default=None, ge=1, le=24 * 90)


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


def _own_entry(db: Session, entry_id: str, p: Principal) -> VaultEntry:
    e = db.get(VaultEntry, entry_id)
    if e is None or e.owner_id != p.user_id:
        raise NotFound("entry not found")
    return e


@router.put("/keys/me")
def put_my_key(body: KeyIn, p: Human, db: DB) -> dict:
    try:
        k = service.set_key(db, p.user_id, body.public_key)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"user_id": k.user_id, "public_key": k.public_key, "alg": k.alg}


@router.get("/keys/{user_id}")
def get_key(user_id: str, p: Me, db: DB) -> dict:
    k = service.get_key(db, user_id)
    if k is None or not service.can_see_key(db, p.user_id, user_id):
        raise NotFound("no vault key")
    return {"user_id": k.user_id, "public_key": k.public_key, "alg": k.alg}


@router.post("/entries")
def create_entry(body: EntryIn, p: Me, db: DB) -> dict:
    try:
        e = service.create_entry(db, p.user_id, body.ciphertext, body.nonce, body.owner_wrapped_key, body.sha256,
                                 body.kind, body.encrypted_meta)
    except ValueError as exc:
        raise _bad(exc) from exc
    return service.entry_dict(db, e, include_content=False)


@router.get("/entries")
def list_entries(p: Me, db: DB) -> list[dict]:
    rows = db.execute(select(VaultEntry).where(VaultEntry.owner_id == p.user_id)
                      .order_by(VaultEntry.created_at.desc())).scalars()
    return [service.entry_dict(db, e, include_content=False) for e in rows]


@router.get("/entries/{entry_id}")
def get_entry(entry_id: str, p: Me, db: DB) -> dict:
    return service.entry_dict(db, _own_entry(db, entry_id, p))


@router.delete("/entries/{entry_id}")
def delete_entry(entry_id: str, p: Human, db: DB) -> dict:
    service.delete_entry(db, _own_entry(db, entry_id, p))
    return {"deleted": True}


@router.get("/entries/{entry_id}/proof")
def entry_proof(entry_id: str, p: Me, db: DB) -> dict:
    e = _own_entry(db, entry_id, p)
    try:
        from agora.modules.seal import api as seal_api
    except ImportError as exc:
        raise NotFound("sealing unavailable") from exc
    bundle = seal_api.proof_bundle(db, e.seal_id) if e.seal_id else None
    if bundle is None:
        raise NotFound("no proof")
    return bundle


@router.post("/entries/{entry_id}/shares")
def share_entry(entry_id: str, body: ShareIn, p: Human, db: DB) -> dict:
    e = _own_entry(db, entry_id, p)
    try:
        s = service.create_share(db, e, body.recipient_id, body.wrapped_key, body.expires_at, body.expires_in_hours)
    except PermissionError as exc:
        raise Forbidden(str(exc)) from exc
    except ValueError as exc:
        raise _bad(exc) from exc
    return service.share_dict(s)


@router.get("/entries/{entry_id}/shares")
def list_shares(entry_id: str, p: Me, db: DB) -> list[dict]:
    e = _own_entry(db, entry_id, p)
    return [service.share_dict(s) for s in db.execute(select(VaultShare).where(VaultShare.entry_id == e.id)).scalars()]


@router.get("/entries/{entry_id}/access-log")
def access_log(entry_id: str, p: Me, db: DB) -> list[dict]:
    e = _own_entry(db, entry_id, p)
    rows = db.execute(select(VaultAccess).where(VaultAccess.entry_id == e.id).order_by(VaultAccess.at)).scalars()
    return [{"user_id": a.user_id, "share_id": a.share_id, "action": a.action, "at": a.at.isoformat()} for a in rows]


@router.post("/shares/{share_id}/revoke")
def revoke(share_id: str, p: Me, db: DB) -> dict:
    s = db.get(VaultShare, share_id)
    if s is None or s.owner_id != p.user_id:
        raise NotFound("share not found")
    if s.revoked_at is None:
        s.revoked_at = utcnow()
        db.flush()
    return service.share_dict(s)


@router.get("/shared-with-me")
def shared_with_me(p: Me, db: DB) -> list[dict]:
    rows = db.execute(select(VaultShare).where(VaultShare.recipient_id == p.user_id)).scalars()
    return [service.share_dict(s) for s in rows if service.share_state(s) == "active"]


@router.get("/shares/{share_id}/content", response_model=None)
def share_content(share_id: str, p: Me, db: DB) -> dict | JSONResponse:
    s = db.get(VaultShare, share_id)
    if s is None or s.recipient_id != p.user_id:
        raise NotFound("share not found")
    try:
        return service.open_share(db, s, p.user_id)
    except PermissionError as exc:
        # return (not raise) so get_db commits the denied-access log entry
        return JSONResponse(status_code=410, content={"detail": str(exc)})
    except LookupError as exc:
        raise NotFound(str(exc)) from exc


from .recovery_router import router as _recovery_router

router.include_router(_recovery_router)
