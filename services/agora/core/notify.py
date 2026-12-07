"""Send a notification to a user. The notifications module listens for the `notify` event,
stores it for the merged in-app list and hands it to the push relay."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import events


def notify(db: Session, user_id: str, kind: str, title: str, body: str = "", data: dict | None = None) -> None:
    events.publish(db, "notify", {"user_id": user_id, "kind": kind, "title": title, "body": body, "data": data or {}})
