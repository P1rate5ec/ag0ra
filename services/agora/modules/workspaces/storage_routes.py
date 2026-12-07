"""Workspace storage routes (included by router.py). Behind `AGORA_FLAG_WORKSPACE_STORAGE=1` (OFF by default).

Members get presigned URLs, so file bytes go between the browser and the storage server, never through this API.
Member files live under `files/`; other prefixes are reserved for Agora features (e.g. `houseexam/`, encrypted).
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import BadRequest, NotFound

from . import service
from .models import Workspace
from .storage import NotFoundInStorage, QuotaExceeded, StorageError, check_key, get_storage

router = APIRouter()
USER_PREFIX = "files/"


def _off() -> JSONResponse | None:
    if os.environ.get("AGORA_FLAG_WORKSPACE_STORAGE", "0") != "1":
        return JSONResponse({"detail": "feature not enabled"}, status_code=404)
    return None


def _live(db: Session, workspace_id: str, user_id: str, admin: bool = False) -> Workspace:
    ws = service.get_workspace(db, workspace_id)
    (groups.require_group_admin if admin else groups.require_member)(db, ws.group_id, user_id)
    if ws.state not in service.LIVE_STATES:
        raise NotFound("workspace is not live")
    return ws


def _key(key: str) -> str:
    try:
        return USER_PREFIX + check_key(key.removeprefix(USER_PREFIX))
    except StorageError as exc:
        raise BadRequest(str(exc)) from None


class UploadIn(BaseModel):
    key: str = Field(max_length=500)
    size: int = Field(ge=0)
    expires: int = Field(default=900, ge=60, le=3600)


class DownloadIn(BaseModel):
    key: str = Field(max_length=500)
    expires: int = Field(default=900, ge=60, le=3600)


@router.get("/{workspace_id}/storage")
def storage_usage(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    if (off := _off()) is not None:
        return off
    ws = _live(db, workspace_id, p.user_id)
    return {**get_storage().usage(ws.id).as_dict(), "backend": get_storage().kind,
            "note": "Agora's backend holds this storage's credentials: it is not covered by the encrypted volume."}


@router.get("/{workspace_id}/storage/objects")
def list_objects(workspace_id: str, prefix: str = "", db: Session = Depends(get_db),
                 p: Principal = Depends(get_principal)):
    if (off := _off()) is not None:
        return off
    ws = _live(db, workspace_id, p.user_id)
    items = get_storage().list(ws.id, USER_PREFIX + prefix.removeprefix(USER_PREFIX))
    return {"objects": [{"key": o["key"].removeprefix(USER_PREFIX), "size": o["size"]} for o in items]}


@router.post("/{workspace_id}/storage/upload-url")
def upload_url(workspace_id: str, body: UploadIn, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    if (off := _off()) is not None:
        return off
    ws = _live(db, workspace_id, p.user_id)
    try:
        url = get_storage().presign_put(ws.id, _key(body.key), body.size, body.expires)
    except QuotaExceeded as exc:
        return JSONResponse({"detail": str(exc)}, status_code=413)
    return {"url": url, "method": "PUT", "headers": {"Content-Length": str(body.size)}, "expires_in": body.expires}


@router.post("/{workspace_id}/storage/download-url")
def download_url(workspace_id: str, body: DownloadIn, db: Session = Depends(get_db),
                 p: Principal = Depends(get_principal)):
    if (off := _off()) is not None:
        return off
    ws = _live(db, workspace_id, p.user_id)
    try:
        return {"url": get_storage().presign_get(ws.id, _key(body.key), body.expires), "expires_in": body.expires}
    except NotFoundInStorage:
        raise NotFound("object not found") from None


@router.delete("/{workspace_id}/storage/objects")
def delete_object(workspace_id: str, key: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    if (off := _off()) is not None:
        return off
    ws = _live(db, workspace_id, p.user_id, admin=True)
    get_storage().delete(ws.id, _key(key))
    return {"deleted": key}
