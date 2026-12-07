"""People and groups search. Only what the viewer may already see can produce a hit."""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from agora.core import groups as core_groups
from agora.core.models import Group, User

from .deps import blocked, discoverable_by_email, lazy, log, may_find
from .text import contains, like_pattern, result, snippet, title_score

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CANDIDATES = 200
SNIPPET_FIELDS = ("bio", "topics", "fields", "methods", "open_questions", "goals", "career_stage")


def _visible(db: Session, user: User, viewer_id: str) -> dict[str, Any] | None:
    prof = lazy("profile.api")
    if prof is None:
        return {"user_id": user.id, "display_name": user.display_name}
    return prof.visible_profile(db, user.id, viewer_id)


def _active_humans(db: Session, ids: set[str]) -> dict[str, User]:
    if not ids:
        return {}
    rows = db.execute(select(User).where(User.id.in_(ids), User.status == "active", User.is_agent.is_(False))).scalars()
    return {u.id: u for u in rows}


def _profile_candidates(db: Session, q: str) -> set[str]:
    """Ids whose profile mentions `q` in any field (read-only prefilter; visibility is checked afterwards)."""
    models = lazy("profile.models")
    profile = getattr(models, "Profile", None) if models else None
    if profile is None:
        return set()
    pat = like_pattern(q)
    cols = [profile.display_name, profile.bio, cast(profile.topics, String), cast(profile.fields, String),
            cast(profile.methods, String), cast(profile.open_questions, String), cast(profile.goals, String)]
    stmt = select(profile.user_id).where(or_(*[func.lower(c).like(pat.lower(), escape="\\") for c in cols])).limit(CANDIDATES)
    return set(db.execute(stmt).scalars().all())


def _semantic(db: Session, q: str, exclude: set[str], limit: int) -> dict[str, float]:
    mod = lazy("matching.api")
    if mod is None:
        return {}
    try:
        return {h["user_id"]: float(h.get("score", 0)) for h in mod.search_people(db, q, exclude_user_ids=exclude, limit=limit)}
    except Exception:  # noqa: BLE001
        log.warning("search: meaning-based people search failed")
        return {}


def _person(vis: dict[str, Any], q: str, score: float) -> dict[str, Any]:
    name = vis.get("display_name") or "Member"
    field = next((f for f in SNIPPET_FIELDS if contains(vis.get(f), q)), None)
    field = field or next((f for f in SNIPPET_FIELDS if vis.get(f)), None)
    snip = snippet(vis.get(field), q) if field else ""
    return result("people", vis["user_id"], name, snip, f"/profile/{vis['user_id']}", score)


def _by_email(db: Session, viewer_id: str, q: str, hidden: set[str]) -> list[dict[str, Any]]:
    user = db.execute(select(User).where(func.lower(User.email) == q.lower(), User.status == "active",
                                         User.is_agent.is_(False))).scalars().first()
    if user is None or user.id == viewer_id or user.id in hidden or not discoverable_by_email(db, user.id):
        return []
    if not may_find(db, viewer_id, user.id):
        return []
    vis = _visible(db, user, viewer_id)
    return [_person(vis, q, 1.0)] if vis else []


def search_people(db: Session, viewer_id: str, q: str, limit: int) -> list[dict[str, Any]]:
    hidden = blocked(db, viewer_id)
    if EMAIL.match(q):  # an address is looked up exactly, and only for members who opted in
        return _by_email(db, viewer_id, q, hidden)
    pat = like_pattern(q).lower()
    by_name = set(db.execute(select(User.id).where(func.lower(User.display_name).like(pat, escape="\\"))
                             .limit(CANDIDATES)).scalars().all())
    sem = _semantic(db, q, hidden | {viewer_id}, limit)
    ids = (by_name | _profile_candidates(db, q) | set(sem)) - hidden - {viewer_id}
    out = []
    for uid, user in _active_humans(db, ids).items():
        vis = _visible(db, user, viewer_id)
        if not vis:
            continue
        text = title_score(vis.get("display_name") or "", q)
        if not text and any(contains(vis.get(f), q) for f in SNIPPET_FIELDS):
            text = 0.5
        score = max(text, 0.6 * sem.get(uid, 0.0))
        if score <= 0 or not may_find(db, viewer_id, uid):  # a hidden field alone never makes a hit
            continue
        out.append(_person(vis, q, score))
    out.sort(key=lambda r: -r["score"])
    return out[:limit]


def _discoverable(g: Group) -> bool:
    meta = g.meta or {}
    return meta.get("discoverable") is True or meta.get("listed") is True or meta.get("visibility") in ("public", "discoverable")


def search_groups(db: Session, viewer_id: str, q: str, limit: int) -> list[dict[str, Any]]:
    pat = like_pattern(q).lower()
    rows = db.execute(select(Group).where(or_(func.lower(Group.name).like(pat, escape="\\"),
                                              func.lower(Group.description).like(pat, escape="\\")))
                      .limit(CANDIDATES)).scalars().all()
    hidden = blocked(db, viewer_id)
    out = []
    for g in rows:
        member = core_groups.is_member(db, g.id, viewer_id)
        if not member and not (_discoverable(g) and g.status == "open" and g.kind != "interview"
                               and g.created_by not in hidden):
            continue
        score = title_score(g.name, q) or 0.5
        out.append(result("groups", g.id, g.name, snippet(g.description, q), f"/chats/{g.id}",
                          min(1.0, score + (0.05 if member else 0)), member=member))
    out.sort(key=lambda r: -r["score"])
    return out[:limit]
