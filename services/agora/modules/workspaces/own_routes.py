"""Routes for own-server enrolment, machine heartbeats and mesh devices (included by router.py).

The own-server routes are behind `AGORA_FLAG_OWN_SERVER=1` (OFF by default: needs legal review because groups may
declare regulated-data environments). Mesh device routes work for any workspace with a mesh.
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core import groups
from agora.core.auth import Principal, get_principal, require_admin, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden

from . import ownserver, service
from .installs import InstallsIn

router = APIRouter()


def _flag_on() -> bool:
    return os.environ.get("AGORA_FLAG_OWN_SERVER", "0") == "1"


def _off() -> JSONResponse:
    return JSONResponse({"detail": "feature not enabled"}, status_code=404)


class Declaration(BaseModel):
    administrator: str = Field(description="Who administers the machine (a person, team or IT office)")
    policy_reference: str = ""
    attested_environment: bool = False
    attestation_note: str = ""


class AdminKeyIn(BaseModel):
    user_id: str
    public_key: str


class EnrolIn(InstallsIn):
    template: str = "mix"
    declaration: Declaration
    admin_keys: list[AdminKeyIn]
    encrypted_volume: bool = False
    platform_fee: bool = False


class EnrolProof(BaseModel):
    token: str
    machine_public_key: str
    proof: str


class DeviceIn(BaseModel):
    label: str = "device"


def _base_url(request: Request) -> str:
    return os.environ.get("AGORA_PUBLIC_URL") or str(request.base_url).rstrip("/")


@router.post("/groups/{group_id}/own-server", status_code=201)
def request_enrolment(group_id: str, body: EnrolIn, request: Request, db: Session = Depends(get_db),
                      p: Principal = Depends(require_human)):
    if not _flag_on():
        return _off()
    r = ownserver.request_enrolment(db, group_id, p.user_id, template=body.template,
                                    declaration=body.declaration.model_dump(),
                                    admin_keys=[k.model_dump() for k in body.admin_keys],
                                    encrypted_volume=body.encrypted_volume, platform_fee=body.platform_fee,
                                    installs=body.selection())
    ws = r["workspace"]
    script = ownserver.install_script(db, ws, r["token"], _base_url(request))
    return {"workspace": service.workspace_dict(db, ws), "expires_at": r["expires_at"].isoformat(),
            "install_script": script,
            "note": "Shown once. Read it, then run it as root on your own machine. The token inside works once and "
                    "expires in one hour. Agora stores only the machine's PUBLIC key and verifies nothing about "
                    "the machine or your declaration."}


@router.post("/{workspace_id}/own-server/token")
def reissue(workspace_id: str, request: Request, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    if not _flag_on():
        return _off()
    ws = service.get_workspace(db, workspace_id)
    groups.require_member(db, ws.group_id, p.user_id)
    token, exp = ownserver.reissue_token(db, ws, p.user_id)
    return {"expires_at": exp.isoformat(), "install_script": ownserver.install_script(db, ws, token, _base_url(request))}


@router.post("/{workspace_id}/own-server/detach")
def detach(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    if not _flag_on():
        return _off()
    ws = service.get_workspace(db, workspace_id)
    groups.require_group_admin(db, ws.group_id, p.user_id)
    ownserver.detach(db, ws, p.user_id, "admin")
    return {"state": ws.state, "data_untouched": True,
            "note": "Nothing on your machine was changed. Run `sudo agora-detach` there to stop the helper services."}


@router.post("/own/{workspace_id}/enrol")
def enrol(workspace_id: str, body: EnrolProof, db: Session = Depends(get_db)):
    """Called by the install script (no user session: the one-time token and the key proof are the credentials)."""
    if not _flag_on():
        return _off()
    return ownserver.complete_enrolment(db, workspace_id, body.token, body.machine_public_key, body.proof)


@router.post("/own/{workspace_id}/heartbeat")
async def heartbeat(workspace_id: str, request: Request, db: Session = Depends(get_db),
                    x_agora_seq: int = Header(), x_agora_timestamp: int = Header(), x_agora_signature: str = Header()):
    if not _flag_on():
        return _off()
    body = await request.body()
    if len(body) > 8192:
        raise Forbidden("heartbeat rejected")
    return ownserver.heartbeat(db, workspace_id, x_agora_seq, x_agora_timestamp, x_agora_signature, body)


@router.post("/{workspace_id}/mesh/devices", status_code=201)
def request_device(workspace_id: str, body: DeviceIn, db: Session = Depends(get_db),
                   p: Principal = Depends(require_human)):
    ws = service.get_workspace(db, workspace_id)
    return ownserver.request_device_key(db, ws, p.user_id, body.label)


@router.get("/{workspace_id}/mesh/devices")
def my_devices(workspace_id: str, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    ws = service.get_workspace(db, workspace_id)
    return {"devices": ownserver.list_devices(db, ws, p.user_id)}


@router.delete("/{workspace_id}/mesh/devices/{device_id}")
def remove_device(workspace_id: str, device_id: str, db: Session = Depends(get_db),
                  p: Principal = Depends(require_human)):
    ws = service.get_workspace(db, workspace_id)
    groups.require_member(db, ws.group_id, p.user_id)
    ownserver.revoke_device(db, ws, device_id, p.user_id)
    return {"revoked": True}


@router.post("/mesh/policy/sync")
def sync_policy(db: Session = Depends(get_db), p: Principal = Depends(require_admin)):
    return {"policy": ownserver.sync_policy(db)}
