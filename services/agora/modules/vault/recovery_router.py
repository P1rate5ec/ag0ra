"""Routes for vault key recovery (mounted by router.py under /v1/vault). Humans who passed the age check only:
an AI agent can never back up, recover, approve or cancel."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_member_human
from agora.core.db import get_db
from agora.core.errors import Conflict, Forbidden, NotFound

from . import recovery

router = APIRouter()
DB = Annotated[Session, Depends(get_db)]
Member = Annotated[Principal, Depends(require_member_human)]


class BackupIn(BaseModel):
    version: int = 1
    ciphertext: str = Field(max_length=recovery.MAX_BACKUP_B64)
    nonce: str = Field(max_length=32)
    key_check: str = Field(max_length=64)


class ShareIn(BaseModel):
    contact_id: str = Field(max_length=64)
    envelope: dict


class ContactsIn(BaseModel):
    threshold: int
    shares: list[ShareIn] = Field(max_length=recovery.MAX_CONTACTS)


class RequestIn(BaseModel):
    temp_public_key: str = Field(max_length=64)


class ApproveIn(BaseModel):
    envelope: dict


def _call(fn, *args):
    try:
        return fn(*args)
    except recovery.RecoveryConflict as exc:
        raise Conflict(str(exc)) from exc
    except recovery.RateLimited as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except PermissionError as exc:
        raise Forbidden(str(exc)) from exc
    except LookupError as exc:
        raise NotFound(str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ---------- recovery-key backup ----------

@router.put("/keys/me/backup")
def put_backup(body: BackupIn, p: Member, db: DB) -> dict:
    b = _call(recovery.put_backup, db, p.user_id, body.ciphertext, body.nonce, body.key_check, body.version)
    return recovery.backup_dict(b)


@router.get("/keys/me/backup")
def get_backup(p: Member, db: DB) -> dict:
    b = recovery.get_backup(db, p.user_id)
    if b is None:
        raise NotFound("no backup")
    return recovery.backup_dict(b)


@router.delete("/keys/me/backup")
def delete_backup(p: Member, db: DB) -> dict:
    return {"deleted": recovery.delete_backup(db, p.user_id)}


# ---------- trusted contacts ----------

@router.put("/recovery/contacts")
def put_contacts(body: ContactsIn, p: Member, db: DB) -> dict:
    rs = _call(recovery.put_contacts, db, p.user_id, body.threshold, [s.model_dump() for s in body.shares])
    return recovery.set_dict(db, rs)


@router.get("/recovery/contacts")
def get_contacts(p: Member, db: DB) -> dict:
    rs = recovery.get_set(db, p.user_id)
    if rs is None:
        return {"threshold": None, "contacts": [], "matches_backup": False, "updated_at": None}
    return recovery.set_dict(db, rs)


@router.delete("/recovery/contacts")
def delete_contacts(p: Member, db: DB) -> dict:
    recovery.delete_recovery_set(db, p.user_id)
    return {"deleted": True}


@router.get("/recovery/held")
def held(p: Member, db: DB) -> list[dict]:
    return recovery.held_for_others(db, p.user_id)


# ---------- recovery requests ----------

@router.post("/recovery/requests")
def create_request(body: RequestIn, p: Member, db: DB) -> dict:
    r = _call(recovery.create_request, db, p.user_id, body.temp_public_key)
    return recovery.request_dict(db, r)


@router.get("/recovery/requests/mine")
def my_request(p: Member, db: DB) -> dict | None:
    r = recovery.latest_request(db, p.user_id)
    return recovery.request_dict(db, r) if r else None


@router.get("/recovery/requests/incoming")
def incoming(p: Member, db: DB) -> list[dict]:
    return recovery.incoming(db, p.user_id)


@router.get("/recovery/requests/{request_id}")
def get_request(request_id: str, p: Member, db: DB) -> dict:
    return recovery.request_dict(db, _call(recovery.own_request, db, p.user_id, request_id))


@router.post("/recovery/requests/{request_id}/cancel")
def cancel(request_id: str, p: Member, db: DB) -> dict:
    r = _call(recovery.own_request, db, p.user_id, request_id)
    _call(recovery.cancel, db, r)
    return recovery.request_dict(db, r)


@router.post("/recovery/requests/{request_id}/complete")
def complete(request_id: str, p: Member, db: DB) -> dict:
    r = _call(recovery.own_request, db, p.user_id, request_id)
    _call(recovery.complete, db, r)
    return recovery.request_dict(db, r)


@router.post("/recovery/requests/{request_id}/approve")
def approve(request_id: str, body: ApproveIn, p: Member, db: DB) -> dict:
    x = _call(recovery.respond, db, request_id, p.user_id, "approved", body.envelope)
    return {"request_id": x.request_id, "decision": x.decision}


@router.post("/recovery/requests/{request_id}/decline")
def decline(request_id: str, p: Member, db: DB) -> dict:
    x = _call(recovery.respond, db, request_id, p.user_id, "declined", None)
    return {"request_id": x.request_id, "decision": x.decision}

