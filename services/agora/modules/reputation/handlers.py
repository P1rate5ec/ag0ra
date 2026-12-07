"""Event subscriptions. Which events earn or undo Radiants is data (data/rules.json), not code.

Deliberately absent: any payments, escrow or purchase event. Nothing is for sale.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import rules, service


def on_rule_event(db: Session, payload: dict[str, Any]) -> None:
    event = payload.get("type", "")
    service.apply_event(db, event, {k: v for k, v in payload.items() if k != "type"})


for _event in rules.subscribed_events():
    subscribe(_event)(on_rule_event)


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    uid = payload.get("user_id")
    if uid:
        service.delete_user_data(db, uid)
