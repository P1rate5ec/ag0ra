"""Decoy-group hits from other modules' existing events (no edits to those modules needed)."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.events import subscribe

from . import decoys

WATCHED = ("group.member_joined", "group.invited", "group.join_requested", "group.updated", "group.role_changed",
           "group.ai_policy_changed", "group.archived")


def _on_group_event(db: Session, payload: dict[str, Any]) -> None:
    gid = payload.get("group_id")
    if gid:
        actor = payload.get("invited_by") or payload.get("user_id")
        decoys.record_access(db, str(gid), str(payload.get("type", "")), {"user_id": actor})


for _event in WATCHED:
    subscribe(_event)(_on_group_event)
