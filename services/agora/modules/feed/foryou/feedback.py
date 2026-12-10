"""What a member tells For you about a post. "Show less like this" and "Show more like this" are explicit and always
honoured; likes and saves are used only while the member has switched on "learn from my likes and saves".
None of it is visible to the author or anyone else."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest
from agora.core.models import User

from .. import interactions, service
from ..models import FeedPost
from . import prefs
from .scoring import CONTENT_AUDIENCES

log = logging.getLogger(__name__)


def _ensure_indexed(db: Session, status: dict[str, Any]) -> None:
    """The post's vector comes from the public-post index; add the post if the index has not seen it yet."""
    if status.get("visibility", "public") not in CONTENT_AUDIENCES:
        return
    sid = str(status["id"])
    if db.execute(select(FeedPost.id).where(FeedPost.status_id == sid)).first() is None:
        service.index_status(db, status)


def give(db: Session, viewer: User, status_id: str, kind: str) -> dict[str, Any]:
    if kind not in prefs.EXPLICIT:
        raise BadRequest("kind must be 'less' or 'more'")
    status = interactions._visible_status(db, viewer, status_id)  # 404 unless this member may see the post
    if str(status.get("account_id")) == viewer.mastodon_account_id:
        raise BadRequest("this is your own post")
    interactions._rate(db, viewer.id, "feed.feedback", 300, 3600)
    author = status.get("_author")
    _ensure_indexed(db, status)
    prefs.set_signal(db, viewer.id, status_id, kind, True, author.id if author is not None else None)
    return {"status_id": status_id, "feedback": kind}


def withdraw(db: Session, viewer: User, status_id: str) -> dict[str, Any]:
    prefs.set_signal(db, viewer.id, status_id, "less", False)  # clears "less" and "more"
    return {"status_id": status_id, "feedback": None}


def on_activity(db: Session, viewer: User, status_id: str, kind: str, on: bool, status: dict[str, Any] | None = None) -> None:
    """Called after a like or save went through. Does nothing unless the member opted in. Never fails the action."""
    try:
        with db.begin_nested():
            if not on:
                prefs.set_signal(db, viewer.id, status_id, kind, False)
                return
            if not prefs.values(db, viewer.id)["learn_from_activity"] or status is None:
                return
            if status.get("visibility", "public") not in CONTENT_AUDIENCES \
                    or str(status.get("account_id")) == viewer.mastodon_account_id:
                return
            author = status.get("_author") or service.user_for_account(db, str(status.get("account_id")))
            _ensure_indexed(db, status)
            prefs.set_signal(db, viewer.id, status_id, kind, True, author.id if author is not None else None)
    except Exception:
        log.warning("for_you activity signal not recorded", exc_info=True)
