from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.events import subscribe

from . import intro, service


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    uid = payload.get("user_id")
    if uid:
        service.purge_user(db, uid)


@subscribe("moderation.blocked")
def on_blocked(db: Session, payload: dict[str, Any]) -> None:
    a, b = payload.get("blocker_id"), payload.get("blocked_id")
    if a and b:
        service.purge_pair(db, a, b)


@sideeffects.handler(service.INTRO_DM)
def _open_intro_dm(db: Session, payload: dict[str, Any]) -> None:
    intro.open_intro_dm(db, payload["interview_id"])
