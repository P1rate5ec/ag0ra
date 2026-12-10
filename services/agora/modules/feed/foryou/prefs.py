"""A member's Home feed preferences and what they told For you ("show less", "show more", and, only while they opt
in, their likes and saves). All of it is private to the member, exported with their data and deleted with them."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest
from agora.core.ids import utcnow
from agora.core.models import User

from ..models import FeedPost, FeedPreference, FeedSignal
from . import params
from .scoring import CONTENT_AUDIENCES, Taste

log = logging.getLogger(__name__)

HOME_DEFAULTS = ("following", "for_you")
EXPLICIT = ("less", "more")
ACTIVITY = ("liked", "saved")
KINDS = EXPLICIT + ACTIVITY
DEFAULTS: dict[str, Any] = {"home_default": "following", "personalize": True, "learn_from_activity": False,
                            "recommendable": True}


def _row(db: Session, user_id: str) -> FeedPreference | None:
    return db.execute(select(FeedPreference).where(FeedPreference.user_id == user_id)).scalar_one_or_none()


def is_minor(db: Session, user_id: str) -> bool:
    """Younger member (13-17)? Unknown counts as yes: the protective answer."""
    try:
        from agora.modules.moderation.api import is_minor as check
    except ImportError:
        return False
    try:
        return bool(check(db, user_id))
    except Exception:
        log.warning("safety_check_failed check=is_minor", exc_info=True)
        return True


def values(db: Session, user_id: str) -> dict[str, Any]:
    row = _row(db, user_id)
    return {k: getattr(row, k) for k in DEFAULTS} if row is not None else dict(DEFAULTS)


def counts(db: Session, user_id: str) -> dict[str, int]:
    rows = db.execute(select(FeedSignal.kind, func.count()).where(FeedSignal.user_id == user_id)
                      .group_by(FeedSignal.kind)).all()
    got = {k: int(n) for k, n in rows}
    return {k: got.get(k, 0) for k in KINDS}


def view(db: Session, user: User) -> dict[str, Any]:
    """What the settings screen shows. A younger member's posts are never suggested to non-followers, whatever the
    stored value says (`recommendable_locked`)."""
    out = values(db, user.id)
    locked = is_minor(db, user.id)
    if locked:
        out["recommendable"] = False
    return {**out, "recommendable_locked": locked, "ranker": params.mode(), "signals": counts(db, user.id)}


def update(db: Session, user: User, changes: dict[str, Any]) -> dict[str, Any]:
    changes = {k: v for k, v in changes.items() if k in DEFAULTS and v is not None}
    if "home_default" in changes and changes["home_default"] not in HOME_DEFAULTS:
        raise BadRequest("bad home_default")
    row = _row(db, user.id)
    if row is None:
        row = FeedPreference(user_id=user.id, **DEFAULTS)
        db.add(row)
    for k, v in changes.items():
        setattr(row, k, v)
    if changes.get("learn_from_activity") is False:  # switching it off forgets what was learned from activity
        db.execute(delete(FeedSignal).where(FeedSignal.user_id == user.id, FeedSignal.kind.in_(ACTIVITY)))
    db.flush()
    return view(db, user)


def not_recommendable(db: Session, user_ids: set[str]) -> set[str]:
    """Authors (of `user_ids`) who asked not to be suggested to people who do not follow them."""
    if not user_ids:
        return set()
    return set(db.execute(select(FeedPreference.user_id).where(
        FeedPreference.user_id.in_(user_ids), FeedPreference.recommendable.is_(False))).scalars().all())


# ---- signals
def set_signal(db: Session, user_id: str, status_id: str, kind: str, on: bool, author_user_id: str | None = None) -> None:
    if kind not in KINDS:
        raise BadRequest("bad kind")
    clear = EXPLICIT if kind in EXPLICIT else (kind,)  # "less" and "more" replace each other
    db.execute(delete(FeedSignal).where(FeedSignal.user_id == user_id, FeedSignal.status_id == status_id,
                                        FeedSignal.kind.in_(clear)))
    if on:
        db.add(FeedSignal(user_id=user_id, status_id=status_id, kind=kind, author_user_id=author_user_id))
    db.flush()
    if on:
        prune(db, user_id)


def prune(db: Session, user_id: str, p: params.Params = params.DEFAULT) -> None:
    """Keep the newest `signal_cap` rows and nothing older than `signal_max_age_days`."""
    cutoff = utcnow() - timedelta(days=p.signal_max_age_days)
    db.execute(delete(FeedSignal).where(FeedSignal.user_id == user_id, FeedSignal.created_at < cutoff))
    extra = db.execute(select(FeedSignal.id).where(FeedSignal.user_id == user_id)
                       .order_by(FeedSignal.created_at.desc(), FeedSignal.id.desc()).offset(p.signal_cap)).scalars().all()
    if extra:
        db.execute(delete(FeedSignal).where(FeedSignal.id.in_(extra)))
    db.flush()


def reset(db: Session, user_id: str) -> int:
    n = db.execute(delete(FeedSignal).where(FeedSignal.user_id == user_id)).rowcount or 0
    db.flush()
    return int(n)


def hidden_status_ids(db: Session, user_id: str) -> set[str]:
    """Posts the member marked "show less like this": those posts themselves are not shown again."""
    return set(db.execute(select(FeedSignal.status_id).where(
        FeedSignal.user_id == user_id, FeedSignal.kind == "less")).scalars().all())


def taste(db: Session, user_id: str, learn_from_activity: bool, p: params.Params = params.DEFAULT) -> Taste:
    """The member's "more" and "less" vectors, from the public-post index (a deleted or non-public post gives none)."""
    cutoff = utcnow() - timedelta(days=p.signal_max_age_days)
    kinds = EXPLICIT + (ACTIVITY if learn_from_activity else ())
    rows = db.execute(
        select(FeedSignal.kind, FeedSignal.author_user_id, FeedPost.embedding, FeedPost.visibility)
        .join(FeedPost, FeedPost.status_id == FeedSignal.status_id, isouter=True)
        .where(FeedSignal.user_id == user_id, FeedSignal.kind.in_(kinds), FeedSignal.created_at >= cutoff)
        .order_by(FeedSignal.created_at.desc(), FeedSignal.id.desc()).limit(p.signal_window * len(kinds))).all()
    out = Taste(more=[], less=[])
    for kind, author_id, emb, vis in rows:
        vec = emb if emb is not None and vis in CONTENT_AUDIENCES else None
        if kind == "less":
            if author_id:
                out.less_authors[author_id] = out.less_authors.get(author_id, 0) + 1
            if vec is not None and len(out.less) < p.signal_window:
                out.less.append(vec)  # type: ignore[union-attr]
        elif vec is not None and len(out.more) < p.signal_window:
            out.more.append(vec)  # type: ignore[union-attr]
    return out


def export(db: Session, user_id: str) -> dict[str, Any]:
    rows = db.execute(select(FeedSignal).where(FeedSignal.user_id == user_id).order_by(FeedSignal.created_at)).scalars().all()
    row = _row(db, user_id)
    return {
        "preferences": {k: getattr(row, k) for k in DEFAULTS} if row is not None else None,
        "signals": [{"status_id": s.status_id, "kind": s.kind, "created_at": s.created_at} for s in rows],
    }


def erase(db: Session, user_id: str) -> None:
    """The member's own rows, and other members' rows that point at this member as an author."""
    db.execute(delete(FeedPreference).where(FeedPreference.user_id == user_id))
    db.execute(delete(FeedSignal).where(FeedSignal.user_id == user_id))
    db.execute(delete(FeedSignal).where(FeedSignal.author_user_id == user_id))
    db.flush()


def forget_status(db: Session, status_id: str) -> None:
    db.execute(delete(FeedSignal).where(FeedSignal.status_id == status_id))
    db.flush()
