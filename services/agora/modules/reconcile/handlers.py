"""Side-effect outbox handlers for reconciliation fixes."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core import sideeffects

from . import service


@sideeffects.handler(service.GROUP_CHANNEL)
def _group_channel(db: Session, payload: dict[str, Any]) -> None:
    service.sync_group_channel(db, payload["group_id"], payload.get("add"), payload.get("remove"))
