from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import api


@subscribe("feed.status")
def on_status(db: Session, payload: dict[str, Any]) -> None:
    api.index_status(db, payload)


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    if payload.get("user_id"):
        api.delete_user_data(db, payload["user_id"])
