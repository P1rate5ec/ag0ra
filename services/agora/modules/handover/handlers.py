"""Event subscriptions: a member leaving a group starts a private exit interview."""
from __future__ import annotations

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import interview


@subscribe("group.member_left")
def on_member_left(db: Session, payload: dict) -> None:
    if payload.get("group_id") and payload.get("user_id"):
        interview.start(db, payload["group_id"], payload["user_id"])
