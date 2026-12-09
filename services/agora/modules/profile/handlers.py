from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import mirror as _mirror  # noqa: F401  (registers the profile.mirror side-effect handler)
from . import service


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    if payload.get("user_id"):
        service.erase(db, payload["user_id"])
