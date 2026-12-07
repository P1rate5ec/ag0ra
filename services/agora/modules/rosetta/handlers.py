from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import api, service


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    if payload.get("user_id"):
        api.delete_user_data(db, payload["user_id"])


@subscribe("profile.updated")
def on_profile_updated(db: Session, payload: dict[str, Any]) -> None:
    """Mark the report stale; regeneration happens on the next read (rate limited), never inside the event."""
    row = service.get_row(db, payload.get("user_id", ""))
    if row is not None:
        row.stale = True
        db.flush()
