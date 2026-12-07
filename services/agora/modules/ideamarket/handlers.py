"""Event subscriptions."""
from __future__ import annotations

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import api


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict) -> None:
    if payload.get("user_id"):
        api.delete_user_data(db, str(payload["user_id"]))
