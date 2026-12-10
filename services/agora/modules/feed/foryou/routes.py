"""Routes of For you, mounted under /v1/feed by the feed router."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from agora.core.auth import Principal, get_principal, require_human
from agora.core.db import get_db
from agora.core.errors import NotFound
from agora.core.models import User

from .. import interactions, service
from . import feedback, params, pipeline, prefs

router = APIRouter()


def _me(db: Session, p: Principal) -> User:
    u = db.get(User, p.user_id)
    if u is None:
        raise NotFound("user not found")
    return u


def timeline(db: Session, me: User, limit: int, seen: list[str] | None = None) -> dict:
    if not me.mastodon_account_id:
        return {"items": [], "feed_linked": False}
    limit = min(max(limit, 1), 100)
    if params.mode() != "personal":
        items = interactions.decorate(db, me, service.rank_for_you(db, me, limit))
        return {"items": items, "feed_linked": True, "ranker": "classic"}
    r = pipeline.run(db, me, limit, seen)
    return {"items": interactions.decorate(db, me, r.items), "feed_linked": True, "ranker": "personal",
            "personalized": r.personalized, "cold_start": r.cold_start}


@router.get("/for-you")
def for_you(limit: int = 40, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    return timeline(db, _me(db, p), limit)


class ForYouIn(BaseModel):
    limit: int = Field(default=40, ge=1, le=100)
    # Posts already shown in this browser tab: ranked lower. Sent in the body (never a URL), used for this one
    # request and not stored.
    seen: list[str] = Field(default_factory=list, max_length=pipeline.MAX_SEEN)


@router.post("/for-you")
def for_you_seen(body: ForYouIn, db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    return timeline(db, _me(db, p), body.limit, body.seen)


@router.get("/for-you/about")
def about(_: Principal = Depends(get_principal)):
    """How For you ranks: every signal with its weight, every adjustment, and what is never used."""
    return params.describe()


@router.get("/preferences")
def get_preferences(db: Session = Depends(get_db), p: Principal = Depends(get_principal)):
    return prefs.view(db, _me(db, p))


class PreferencesIn(BaseModel):
    home_default: Literal["following", "for_you"] | None = None
    personalize: bool | None = None
    learn_from_activity: bool | None = None
    recommendable: bool | None = None


@router.put("/preferences")
def put_preferences(body: PreferencesIn, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    return prefs.update(db, _me(db, p), body.model_dump(exclude_unset=True))


class FeedbackIn(BaseModel):
    kind: Literal["less", "more"]


@router.post("/posts/{status_id}/feedback")
def give_feedback(status_id: str, body: FeedbackIn, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    """"Show less like this" / "Show more like this". Private: the author is never told."""
    return feedback.give(db, _me(db, p), status_id, body.kind)


@router.delete("/posts/{status_id}/feedback")
def withdraw_feedback(status_id: str, db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    return feedback.withdraw(db, _me(db, p), status_id)


@router.delete("/signals")
def reset_signals(db: Session = Depends(get_db), p: Principal = Depends(require_human)):
    """Forget everything For you learned from this member's feedback and activity."""
    return {"deleted": prefs.reset(db, p.user_id)}
