"""Event subscriptions."""
from __future__ import annotations

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import api


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict) -> None:
    api.erase_user(db, payload["user_id"])

