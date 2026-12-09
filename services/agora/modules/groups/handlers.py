"""Event subscriptions for groups (added by the integration agent)."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.events import subscribe


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    if payload.get("user_id"):
        from . import states

        core_groups.erase_user(db, payload["user_id"])
        states.erase_user(db, payload["user_id"])
