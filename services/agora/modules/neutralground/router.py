from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.groups import groups_of
from agora.modules.tripwire.api import exports_open

from . import runs, service
from .config import ng_settings
from .models import AuditEntry, ExportRequest, GroundSession

router = APIRouter(prefix="/neutralground", tags=["neutralground"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class OpenIn(BaseModel):
    group_a_id: str
    group_b_id: str
    purpose: str = Field(default="", max_length=2000)
    meta: dict = Field(default_factory=dict)
    ttl_days: int = Field(default=30, ge=1, le=30)


class Item(BaseModel):
    name: str = Field(max_length=256)
    sha256: str = Field(min_length=64, max_length=64)


class ManifestIn(BaseModel):
    group_id: str
    items: list[Item] = Field(min_length=1, max_length=200)


class ExportIn(BaseModel):
    artifact_name: str = Field(max_length=256)
    sha256: str = Field(min_length=64, max_length=64)
    summary: str = Field(default="", max_length=4000)


class RunIn(BaseModel):
    command: list[str] = Field(min_length=1, max_length=64)
    summary: str = Field(default="", max_length=2000)
    timeout_s: int | None = Field(default=None, ge=1, le=86400)


def _view(db: Session, s: GroundSession, user_id: str) -> dict:
    return service.to_dict(db, s, viewer_group=service.side_of(db, s, user_id))


@router.post("/sessions")
def open_session(body: OpenIn, db: DB, me: Human) -> dict:
    s = service.open_session(db, body.group_a_id, body.group_b_id, me.user_id, body.purpose, body.meta, body.ttl_days)
    return _view(db, s, me.user_id)


@router.get("/sessions")
def my_sessions(db: DB, me: Me) -> list[dict]:
    gids = [g.id for g in groups_of(db, me.user_id)]
    if not gids:
        return []
    rows = db.execute(select(GroundSession).where(
        (GroundSession.group_a_id.in_(gids)) | (GroundSession.group_b_id.in_(gids)))).scalars().all()
    return [_view(db, s, me.user_id) for s in rows]


@router.get("/sessions/{session_id}")
def get_session(session_id: str, db: DB, me: Me) -> dict:
    s = service.get_session(db, session_id)
    service.side_of(db, s, me.user_id)
    service.expire_if_due(db, s)
    return _view(db, s, me.user_id)


@router.post("/sessions/{session_id}/accept")
def accept(session_id: str, db: DB, me: Human) -> dict:
    return _view(db, service.accept_session(db, session_id, me.user_id), me.user_id)


@router.post("/sessions/{session_id}/cancel")
def cancel(session_id: str, db: DB, me: Human) -> dict:
    return _view(db, service.cancel_session(db, session_id, me.user_id), me.user_id)


@router.post("/sessions/{session_id}/manifest")
def manifest(session_id: str, body: ManifestIn, db: DB, me: Me) -> dict:
    service.submit_manifest(db, session_id, body.group_id, me.user_id, [i.model_dump() for i in body.items])
    return _view(db, service.get_session(db, session_id), me.user_id)


@router.post("/sessions/{session_id}/exports", dependencies=[Depends(exports_open)])
def request_export(session_id: str, body: ExportIn, db: DB, me: Me) -> dict:
    e = service.request_export(db, session_id, me.user_id, body.artifact_name, body.sha256, body.summary)
    return service.export_dict(e)


@router.post("/exports/{export_id}/sign", dependencies=[Depends(exports_open)])
def sign(export_id: str, db: DB, me: Human) -> dict:
    return service.export_dict(service.sign_export(db, export_id, me.user_id))


@router.get("/exports/{export_id}", dependencies=[Depends(exports_open)])
def get_export(export_id: str, db: DB, me: Me) -> dict:
    e = db.get(ExportRequest, export_id)
    if e is None:
        from agora.core.errors import NotFound

        raise NotFound("export not found")
    service.side_of(db, service.get_session(db, e.session_id), me.user_id)
    return service.export_dict(e)


@router.post("/sessions/{session_id}/wipe")
def wipe(session_id: str, db: DB, me: Human) -> dict:
    return _view(db, service.wipe(db, session_id, me.user_id), me.user_id)


@router.get("/sessions/{session_id}/audit")
def audit(session_id: str, db: DB, me: Me) -> list[dict]:
    s = service.get_session(db, session_id)
    service.side_of(db, s, me.user_id)
    rows = db.execute(select(AuditEntry).where(AuditEntry.session_id == s.id)
                      .order_by(AuditEntry.created_at)).scalars().all()
    return [{"actor_id": a.actor_id, "action": a.action, "data": a.data, "at": service._iso(a.created_at)}
            for a in rows]


@router.post("/sessions/{session_id}/inputs")
async def stage_input(session_id: str, request: Request, db: DB, me: Me,
                      group_id: str = Query(...), name: str = Query(..., max_length=256)) -> dict:
    """Raw request body = the file's bytes (application/octet-stream)."""
    cap = ng_settings().max_input_mb * 1024 * 1024
    if int(request.headers.get("content-length") or 0) > cap:
        from agora.core.errors import BadRequest

        raise BadRequest("input too large")
    data = await request.body()
    if len(data) > cap:
        from agora.core.errors import BadRequest

        raise BadRequest("input too large")
    return runs.stage_input(db, session_id, group_id, me.user_id, name, data)


@router.post("/sessions/{session_id}/runs")
def run_job(session_id: str, body: RunIn, db: DB, me: Human) -> dict:
    return runs.run_dict(runs.run_job(db, session_id, me.user_id, body.command, body.summary, body.timeout_s))


@router.get("/sessions/{session_id}/runs")
def list_runs(session_id: str, db: DB, me: Me) -> list[dict]:
    s = service.get_session(db, session_id)
    service.side_of(db, s, me.user_id)
    return [runs.run_dict(r) for r in runs.list_runs(db, s.id)]


@router.get("/exports/{export_id}/content", dependencies=[Depends(exports_open)])
def export_content(export_id: str, db: DB, me: Me) -> Response:
    name, data = runs.released_output(db, export_id, me.user_id)
    safe = name.replace("/", "_").replace('"', "")
    return Response(content=data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{safe}"'})
