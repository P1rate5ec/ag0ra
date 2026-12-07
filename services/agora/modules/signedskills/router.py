from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import Forbidden, NotFound

from . import crypto
from . import service as svc
from .models import SSRevocation, SSSkill, SSVersion

router = APIRouter(prefix="/signedskills", tags=["signedskills"])


class KeyIn(BaseModel):
    public_key: str = Field(max_length=128)


class SkillIn(BaseModel):
    name: str = Field(max_length=120)
    description: str = Field(default="", max_length=2000)
    instructions: str = Field(max_length=20000)
    tools: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    tests: list[dict[str, Any]] = Field(max_length=50)
    skill_id: str | None = None


class SigIn(BaseModel):
    signature: str = Field(max_length=256)


class RevokeIn(BaseModel):
    reason: str = Field(default="", max_length=1000)


class InstallIn(BaseModel):
    target_kind: str
    target_id: str


@router.put("/keys/me")
def put_key(body: KeyIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    row = svc.set_key(db, p.user_id, body.public_key)
    return {"public_key": row.public_key}


@router.get("/keys/me")
def my_key(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    row = svc.get_key(db, p.user_id)
    return {"public_key": row.public_key if row else None, "expert": svc.expert_evidence(db, p.user_id)}


@router.get("/agora-key")
def agora_key(p: Principal = Depends(get_principal)) -> dict:
    return {"public_key": crypto.server_public_key()}


@router.post("/skills", status_code=201)
def create(body: SkillIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    v = svc.create_version(db, p.user_id, body.model_dump(exclude={"skill_id"}), body.skill_id)
    return svc.view(db, v)


def _visible(db: Session, v: SSVersion, uid: str) -> None:
    skill = db.get(SSSkill, v.skill_id)
    if v.status == "draft" and (skill is None or skill.author_id != uid):
        raise NotFound("version not found")


@router.get("/skills")
def directory(q: str | None = None, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return svc.search(db, q)


@router.get("/skills/mine")
def mine(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(SSVersion).join(SSSkill, SSSkill.id == SSVersion.skill_id)
                      .where(SSSkill.author_id == p.user_id).order_by(SSVersion.created_at.desc())).scalars()
    return [svc.view(db, v, full=False) for v in rows]


@router.get("/versions/{version_id}")
def get_version(version_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> dict:
    v = svc.get_version(db, version_id)
    _visible(db, v, p.user_id)
    return {**svc.view(db, v), "verification": svc.verify_version(db, v)}


@router.post("/versions/{version_id}/sign")
def sign(version_id: str, body: SigIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.view(db, svc.author_sign(db, p.user_id, version_id, body.signature), full=False)


@router.post("/versions/{version_id}/test")
def test(version_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.view(db, svc.run_tests(db, p.user_id, version_id))


@router.post("/versions/{version_id}/endorse")
def endorse(version_id: str, body: SigIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.view(db, svc.endorse(db, p.user_id, version_id, body.signature), full=False)


@router.post("/versions/{version_id}/revoke")
def revoke(version_id: str, body: RevokeIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.view(db, svc.revoke(db, p.user_id, p.is_admin, version_id, body.reason), full=False)


@router.get("/revocations")
def revocations(p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    return [{"version_id": r.version_id, "reason": r.reason, "revoked_at": r.created_at}
            for r in db.execute(select(SSRevocation)).scalars()]


@router.post("/versions/{version_id}/install", status_code=201)
def install(version_id: str, body: InstallIn, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> dict:
    return svc.install(db, p.user_id, version_id, body.target_kind, body.target_id)


@router.delete("/installs/{install_id}", status_code=204)
def uninstall(install_id: str, p: Principal = Depends(require_human), db: Session = Depends(get_db)) -> None:
    svc.uninstall(db, p.user_id, install_id)


@router.get("/installs")
def installs(target_kind: str, target_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)) -> list[dict]:
    from agora.core import groups

    if target_kind == "group":
        groups.require_member(db, target_id, p.user_id)
    elif target_id != p.user_id:
        raise Forbidden("not yours")
    return svc.installed_for(db, target_kind, target_id)
