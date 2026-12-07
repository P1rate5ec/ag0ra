from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.core.groups import groups_of

from . import service
from .models import AnalysisAudit, AnalysisPackage, AnalysisResult

router = APIRouter(prefix="/travelinganalysis", tags=["travelinganalysis"])
DB = Annotated[Session, Depends(get_db)]
Me = Annotated[Principal, Depends(get_principal)]
Human = Annotated[Principal, Depends(require_human)]


class SubmitIn(BaseModel):
    owner_group_id: str
    title: str = Field(max_length=200)
    description: str = Field(default="", max_length=4000)
    data_ref: str = Field(default="", max_length=200)
    code_sha256: str = Field(min_length=64, max_length=64)
    manifest: dict


class ReviewIn(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=2000)
    min_count: int | None = Field(default=None, ge=1, le=1000)


class DecideIn(BaseModel):
    release: bool


def _view(db: Session, p: AnalysisPackage, user_id: str) -> dict:
    return service.package_dict(db, p, service.role_of(db, p, user_id))


@router.post("/packages")
def submit(body: SubmitIn, db: DB, me: Human) -> dict:
    p = service.submit(db, me.user_id, body.owner_group_id, body.title, body.code_sha256, body.manifest,
                       body.data_ref, body.description)
    return _view(db, p, me.user_id)


@router.get("/packages")
def mine(db: DB, me: Me) -> list[dict]:
    gids = [g.id for g in groups_of(db, me.user_id)]
    stmt = select(AnalysisPackage).where((AnalysisPackage.requester_id == me.user_id)
                                         | AnalysisPackage.owner_group_id.in_(gids or ["-"]))
    return [_view(db, p, me.user_id) for p in db.execute(stmt).scalars()]


@router.get("/packages/{pkg_id}")
def get(pkg_id: str, db: DB, me: Me) -> dict:
    return _view(db, service.get_package(db, pkg_id), me.user_id)


@router.post("/packages/{pkg_id}/review")
def review(pkg_id: str, body: ReviewIn, db: DB, me: Human) -> dict:
    return _view(db, service.review(db, pkg_id, me.user_id, body.approve, body.note, body.min_count), me.user_id)


@router.post("/packages/{pkg_id}/archive")
async def upload_archive(pkg_id: str, request: Request, db: DB, me: Human) -> dict:
    """Raw body = the code archive (tar.gz) whose sha256 is the sealed code_sha256 (requester only)."""
    from agora.core.errors import BadRequest

    from .store import MAX_ARCHIVE_MB

    if int(request.headers.get("content-length") or 0) > MAX_ARCHIVE_MB * 1024 * 1024:
        raise BadRequest("archive too large")
    return service.upload_archive(db, pkg_id, me.user_id, await request.body())


@router.post("/packages/{pkg_id}/run")
def run(pkg_id: str, db: DB, me: Human) -> dict:
    return service.result_dict(service.run(db, pkg_id, me.user_id), "owner")


@router.post("/results/{result_id}/decide")
def decide(result_id: str, body: DecideIn, db: DB, me: Human) -> dict:
    return service.result_dict(service.decide_result(db, result_id, me.user_id, body.release), "owner")


@router.get("/results/{result_id}")
def get_result(result_id: str, db: DB, me: Me) -> dict:
    res = db.get(AnalysisResult, result_id)
    if res is None:
        raise NotFound("result not found")
    role = service.role_of(db, service.get_package(db, res.package_id), me.user_id)
    return service.result_dict(res, role)


@router.get("/packages/{pkg_id}/audit")
def audit(pkg_id: str, db: DB, me: Me) -> list[dict]:
    p = service.get_package(db, pkg_id)
    role = service.role_of(db, p, me.user_id)
    rows = db.execute(select(AnalysisAudit).where(AnalysisAudit.package_id == p.id)
                      .order_by(AnalysisAudit.created_at)).scalars().all()
    out = []
    for a in rows:
        data = a.data if role == "owner" else {k: v for k, v in a.data.items() if k != "violations"}
        out.append({"actor_id": a.actor_id, "action": a.action, "data": data, "at": service.iso(a.created_at)})
    return out
