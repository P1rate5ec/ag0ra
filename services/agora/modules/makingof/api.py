"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import timeline
from .models import MakingofOptIn, MakingofStory


def timeline_for(db: Session, group_id: str, requester_id: str, manuscript_id: str | None = None,
                 subject_id: str | None = None) -> list[dict[str, Any]]:
    """Timeline items for a group (caller must have checked membership). Private items only with their owner's opt-in."""
    return timeline.collect(db, group_id, requester_id, manuscript_id, subject_id)[0]


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    opts = db.execute(select(MakingofOptIn).where(MakingofOptIn.owner_id == user_id)).scalars().all()
    stories = db.execute(select(MakingofStory).where(MakingofStory.created_by == user_id)).scalars().all()
    return {"optins": [{"item_kind": o.item_kind, "item_id": o.item_id, "group_id": o.group_id} for o in opts],
            "stories": [{"id": s.id, "group_id": s.group_id, "status": s.status, "claims": s.claims} for s in stories]}


def delete_user_data(db: Session, user_id: str) -> None:
    db.execute(delete(MakingofOptIn).where(MakingofOptIn.owner_id == user_id))
