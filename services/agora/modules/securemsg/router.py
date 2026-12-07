"""Routes under /v1/securemsg. User ids and device ids of OTHER people never appear in URL paths or query
strings, so access logs and proxies cannot record who looked up whom."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound

from . import service

router = APIRouter(prefix="/securemsg", tags=["securemsg"])
DB = Annotated[Session, Depends(get_db)]
Human = Annotated[Principal, Depends(require_human)]  # AI agents never hold E2E keys


class DeviceIn(BaseModel):
    suite: str = Field(max_length=32)
    bundle: dict | None = None
    openpgp_key: str | None = Field(default=None, max_length=service.MAX_PGP_KEY)


class BundleIn(BaseModel):
    bundle: dict


class BundlesQuery(BaseModel):
    user_ids: list[str] = Field(max_length=50)


class DeliveryIn(BaseModel):
    device_id: str = Field(max_length=64)
    wrapped_key: dict | None = None


class MessageIn(BaseModel):
    mode: str = Field(max_length=32)
    header: dict
    nonce: str = Field(default="", max_length=32)
    ciphertext: str = Field(max_length=service.MAX_CIPHERTEXT)
    deliveries: list[DeliveryIn] = Field(max_length=service.MAX_DELIVERIES)
    expires_in_seconds: int | None = Field(default=None, ge=60)


class DeviceRef(BaseModel):
    device_id: str = Field(max_length=64)


class AckIn(DeviceRef):
    delivery_ids: list[str] = Field(max_length=500)


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


@router.get("/config")
def config(p: Human) -> dict:
    """What this server accepts, so clients offer the post-quantum suite only when it is switched on."""
    return {"suites": list(service.enabled_suites()), "default_suite": service.DEFAULT_SUITE,
            "pq_enabled": service.pq_enabled(), "retention_days": service.retention_days(),
            "max_devices": service.MAX_DEVICES, "min_expiry_seconds": 60}


@router.post("/devices")
def register_device(body: DeviceIn, p: Human, db: DB) -> dict:
    try:
        dev = service.register_device(db, p.user_id, body.suite, body.bundle, body.openpgp_key)
    except service.Rejected as exc:
        raise _bad(exc) from exc
    return service.public_view(dev)


@router.get("/devices/me")
def my_devices(p: Human, db: DB) -> dict:
    return {"devices": [service.public_view(d) for d in service.active_devices(db, p.user_id)]}


@router.put("/devices/{device_id}/prekey")
def rotate_prekey(device_id: str, body: BundleIn, p: Human, db: DB) -> dict:
    try:
        return service.public_view(service.rotate_prekey(db, p.user_id, device_id, body.bundle))
    except LookupError as exc:
        raise NotFound("device not found") from exc
    except service.Rejected as exc:
        raise _bad(exc) from exc


@router.delete("/devices/{device_id}")
def revoke_device(device_id: str, p: Human, db: DB) -> dict:
    try:
        service.revoke_device(db, p.user_id, device_id)
    except LookupError as exc:
        raise NotFound("device not found") from exc
    return {"revoked": device_id}


@router.post("/bundles/query")
def query_bundles(body: BundlesQuery, p: Human, db: DB) -> dict:
    return {"users": service.bundles_for(db, p.user_id, body.user_ids)}


@router.post("/conversations/new-id")
def new_conversation_id(p: Human) -> dict:
    return {"conv_id": service.new_conv_id()}


@router.post("/messages")
def send_message(body: MessageIn, p: Human, db: DB) -> dict:
    try:
        msg = service.send(db, p.user_id, body.mode, body.header, body.nonce, body.ciphertext,
                           [d.model_dump() for d in body.deliveries], body.expires_in_seconds)
    except service.Rejected as exc:
        raise _bad(exc) from exc
    return {"id": msg.id, "expires_at": msg.expires_at.isoformat()}


@router.post("/inbox/fetch")
def fetch_inbox(body: DeviceRef, p: Human, db: DB) -> dict:
    try:
        return {"items": service.inbox(db, p.user_id, body.device_id)}
    except LookupError as exc:
        raise NotFound("device not found") from exc


@router.post("/inbox/ack")
def ack_inbox(body: AckIn, p: Human, db: DB) -> dict:
    try:
        return {"deleted": service.ack(db, p.user_id, body.device_id, body.delivery_ids)}
    except LookupError as exc:
        raise NotFound("device not found") from exc
