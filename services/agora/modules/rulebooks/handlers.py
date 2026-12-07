from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import api, service

log = logging.getLogger(__name__)

try:
    from agora.modules.governance import api as _gov

    _gov.register_action(service.GOV_ACTION, service.on_vote_passed)
except ImportError:  # pragma: no cover - governance missing: adoption votes disabled
    log.warning("governance.api.register_action missing; rulebook votes disabled")


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict) -> None:
    if payload.get("user_id"):
        api.delete_user_data(db, payload["user_id"])


@subscribe("group.member_left")
def on_member_left(db: Session, payload: dict) -> None:
    if payload.get("group_id") and payload.get("user_id"):
        service.record_exit(db, payload["group_id"], payload["user_id"])
