"""Sign-in alerts from Keycloak events (relayed by the account module) and cleanup on account deletion."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import service, signout  # noqa: F401  (signout registers its side-effect handlers)


@subscribe("account.keycloak_event")
def on_keycloak_event(db: Session, payload: dict[str, Any]) -> None:
    etype = str(payload.get("type") or "").upper()
    if etype == "LOGIN":
        service.record_login(db, payload)
    elif etype in service.CREDENTIAL_EVENTS:
        service.credential_changed(db, payload)


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    if payload.get("user_id"):
        service.delete_user_data(db, str(payload["user_id"]))
