"""Erase a member's support tickets when their account is deleted."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import service


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    uid = payload.get("user_id")
    if uid:
        service.erase_user(db, uid)
