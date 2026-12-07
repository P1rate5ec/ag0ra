from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe
from agora.core.models import User

from . import service


@subscribe("user.created")
def on_user_created(db: Session, payload: dict[str, Any]) -> None:
    service.provision_user(db, payload["user_id"])


@subscribe("user.banned")
def on_user_banned(db: Session, payload: dict[str, Any]) -> None:
    """The one safety layer: whoever publishes user.banned, it applies on Zulip and Mastodon."""
    user = db.get(User, payload["user_id"])
    if user is not None:
        if user.status == "active":
            user.status = "banned"
        service.deactivate_everywhere(db, user)


@subscribe("user.unbanned")
def on_user_unbanned(db: Session, payload: dict[str, Any]) -> None:
    user = db.get(User, payload["user_id"])
    if user is not None:
        service.reactivate_everywhere(db, user)


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    user = db.get(User, payload["user_id"])
    if user is not None:
        service.deactivate_everywhere(db, user, delete=True)
    from .feedlink import forget_user
    from .lifecycle import forget

    forget_user(db, payload["user_id"])
    forget(db, payload["user_id"])
