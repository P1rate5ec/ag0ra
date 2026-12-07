"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import service
from .models import SSInstall, SSKey, SSSignature, SSSkill, SSVersion


def installed_skills(db: Session, target_kind: str, target_id: str) -> list[dict[str, Any]]:
    """Verified, unrevoked installed skills for a group ("group") or a personal agent/user ("personal").
    `instructions` is untrusted configuration: put it in messages, never a system prompt. `allowed_tools` and
    `granted_scopes` are always empty: a skill cannot widen an agent's permissions."""
    return service.installed_for(db, target_kind, target_id)


def verify_version(db: Session, version_id: str) -> dict[str, Any]:
    v = db.get(SSVersion, version_id)
    return service.verify_version(db, v) if v else {"ok": False}


def _rows(db: Session, model, col, uid: str) -> list[dict]:
    return [{c.name: getattr(r, c.name) for c in model.__table__.columns}
            for r in db.execute(select(model).where(col == uid)).scalars()]


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    skills = db.execute(select(SSSkill).where(SSSkill.author_id == user_id)).scalars().all()
    versions = [v for s in skills for v in db.execute(select(SSVersion).where(SSVersion.skill_id == s.id)).scalars()]
    return {"key": _rows(db, SSKey, SSKey.user_id, user_id), "skills": [{"id": s.id, "name": s.name} for s in skills],
            "versions": [{"id": v.id, "sha256": v.sha256, "status": v.status} for v in versions],
            "signatures": _rows(db, SSSignature, SSSignature.signer_id, user_id),
            "installs": _rows(db, SSInstall, SSInstall.installed_by, user_id)}


def delete_user_data(db: Session, user_id: str) -> None:
    """Key and endorsements go; authored versions are revoked (a signed text without its author must not stay installable)."""
    for s in db.execute(select(SSSkill).where(SSSkill.author_id == user_id)).scalars():
        for v in db.execute(select(SSVersion).where(SSVersion.skill_id == s.id, SSVersion.status != "revoked")).scalars():
            service.revoke(db, user_id, True, v.id, "author account deleted")
    db.execute(delete(SSKey).where(SSKey.user_id == user_id))
    db.execute(delete(SSSignature).where(SSSignature.signer_id == user_id, SSSignature.kind == "endorse"))
    db.execute(delete(SSInstall).where(SSInstall.installed_by == user_id))
    db.flush()
