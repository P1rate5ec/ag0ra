"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from agora.core.models import User

from . import service
from .models import FeedDeadEnd, FeedPost
from .ranking import Weights

__all__ = ["Weights", "delete_user_data", "export_user_data", "index_status", "rank_for_you"]


def index_status(db: Session, status: dict[str, Any]) -> FeedPost | None:
    """Index a status ({status_id|id, account_id, text, created_at, visibility}) with an embedding."""
    return service.index_status(db, status)


def rank_for_you(db: Session, user_id: str, limit: int = 40, weights: Weights | None = None) -> list[dict[str, Any]]:
    user = db.get(User, user_id)
    return service.rank_for_you(db, user, limit, weights) if user else []


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    posts = db.execute(select(FeedPost).where(FeedPost.user_id == user_id)).scalars().all()
    ends = db.execute(select(FeedDeadEnd).where(FeedDeadEnd.author_id == user_id)).scalars().all()
    from .foryou import prefs

    return {
        "for_you": prefs.export(db, user_id),
        "posts": [{"status_id": p.status_id, "text": p.text, "visibility": p.visibility, "posted_at": p.posted_at} for p in posts],
        "dead_ends": [{"id": d.id, "title": d.title, "body": d.body, "methods": d.methods, "visibility": d.visibility,
                       "created_at": d.created_at} for d in ends],
    }


def delete_user_data(db: Session, user_id: str) -> None:
    db.execute(delete(FeedPost).where(FeedPost.user_id == user_id))
    db.execute(delete(FeedDeadEnd).where(FeedDeadEnd.author_id == user_id))
    from sqlalchemy import update

    from .foryou import prefs

    prefs.erase(db, user_id)

    from .models import FeedDiscussion

    db.execute(update(FeedDiscussion).where(FeedDiscussion.created_by == user_id).values(created_by=""))  # shared group stays
    db.flush()
