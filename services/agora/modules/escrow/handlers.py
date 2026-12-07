"""Event subscriptions: apply a governance dispute resolution to the escrow deal it concerns."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe


@subscribe("governance.dispute_resolved")
def on_dispute_resolved(db: Session, payload: dict[str, Any]) -> None:
    if payload.get("subject_kind") != "escrow_deal":
        return
    from .settlement import apply_resolution, note_unsplit_resolution, parse_resolution

    split = parse_resolution(payload.get("resolution"))
    if split is None or payload.get("resolved") is False:
        note_unsplit_resolution(db, payload["dispute_id"], payload)
        return
    apply_resolution(db, payload["dispute_id"], split, actor=None)


@subscribe("user.deleted")
def on_user_deleted(db: Session, payload: dict[str, Any]) -> None:
    uid = payload.get("user_id")
    if uid:
        from .api import delete_user_data

        delete_user_data(db, uid)
