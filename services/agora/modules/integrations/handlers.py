from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import service


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    if payload.get("user_id"):
        service.delete_all(db, payload["user_id"])


@subscribe("user.created")
def on_user_created(db: Session, payload: dict[str, Any]) -> None:
    """A member who signed in with ORCID owns that iD: other members' unverified claims of it are removed (silently;
    verified ownership wins). The user row carries the iD from the ORCID identity provider's claim."""
    uid = payload.get("user_id")
    if uid:
        service.supersede_claims(db, uid, service.verified_orcid(db, uid))
