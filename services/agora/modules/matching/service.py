"""Suggestions, save/skip, outcomes, people search."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core.db import nearest
from agora.core.embeddings import embed_one, tokenize
from agora.core.errors import BadRequest, NotFound
from agora.core.models import User

from . import deps, ranking
from .fingerprint import get_fingerprint, refresh
from .models import Fingerprint, Outcome, Saved

POOL_FACTOR = 5
MAX_POOL = 500  # hard cap on candidates looked at per suggestions call (retrieval widens in batches up to this)


def _active_humans(db: Session, ids: list[str]) -> dict[str, User]:
    if not ids:
        return {}
    rows = db.execute(
        select(User).where(User.id.in_(ids), User.status == "active", User.is_agent.is_(False))
    ).scalars()
    return {u.id: u for u in rows}


def _skipped_and_saved(db: Session, user_id: str) -> set[str]:
    skipped = db.execute(
        select(Outcome.other_id).where(Outcome.user_id == user_id, Outcome.kind == "skip")
    ).scalars()
    saved = db.execute(select(Saved.other_id).where(Saved.user_id == user_id)).scalars()
    return set(skipped) | set(saved)


def excluded_ids(db: Session, user_id: str) -> set[str]:
    return (
        {user_id}
        | deps.blocked_ids(db, user_id)
        | deps.connected_or_pending(db, user_id)
        | _skipped_and_saved(db, user_id)
    )


def card(db: Session, viewer: Fingerprint, other: Fingerprint, user: User, feats: dict, s: float) -> dict:
    visible = deps.visible_profile(db, other.user_id, viewer.user_id)
    shown = ranking.shown_features(feats, visible)  # audit N4: never name what the viewer may not see
    fields = list((visible or {}).get("fields") or [])
    return {
        "user_id": other.user_id,
        "display_name": user.display_name,
        "score": round(s, 4),
        "why": ranking.why_line(viewer, other, feats, visible),
        "headline": headline(visible),
        "fields": fields,
        "cross_field": feats["cross"] >= 0.5 and bool(fields),
        "shared_methods": shown["methods"],
        "shared_topics": shown["topics"],
    }


def headline(visible: dict | None) -> str:
    """One line under the name: career stage and fields, only what the viewer may see (review #19)."""
    if not visible:
        return ""
    stage = str(visible.get("career_stage") or "").replace("_", " ")
    fields = ", ".join((visible.get("fields") or [])[:2])
    return " · ".join(x for x in (stage[:1].upper() + stage[1:], fields) if x)


def suggestions(db: Session, user_id: str, limit: int = 10) -> list[dict]:
    viewer = get_fingerprint(db, user_id) or refresh(db, user_id)
    if viewer is None or not viewer.vector:
        return []  # cold start: nothing to match on until the profile or works exist
    excluded = excluded_ids(db, user_id)
    w = ranking.get_weights(db)
    scored: list[tuple[float, Fingerprint, User, dict]] = []
    seen: set[str] = set()
    batch = limit * POOL_FACTOR + 10
    # Per-pair filters (blocked by the other side, pending requests, hard rules, age rules, inactive users) run after
    # retrieval, so filtered people could use up the pool and fewer than `limit` cards came back. Fetch the next
    # nearest batch (excluding everyone already looked at) until `limit` people pass or MAX_POOL were looked at.
    while len(scored) < limit and len(seen) < MAX_POOL:
        k = min(batch, MAX_POOL - len(seen))
        pool = nearest(db, Fingerprint, Fingerprint.vector, viewer.vector, k=k,
                       where=[Fingerprint.user_id.not_in(excluded | seen)])
        seen |= {fp.user_id for fp, _ in pool}
        scored += _eligible(db, viewer, pool, w)
        if len(pool) < k:
            break  # nobody left to look at
    scored.sort(key=lambda t: (-t[0], t[1].user_id))
    return [card(db, viewer, o, u, f, s) for s, o, u, f in scored[:limit]]


def _eligible(db: Session, viewer: Fingerprint, pool: list[tuple[Fingerprint, float]],
              w: dict[str, float]) -> list[tuple[float, Fingerprint, User, dict]]:
    """Score the candidates that pass every per-pair rule."""
    user_id = viewer.user_id
    users = _active_humans(db, [fp.user_id for fp, _ in pool])
    out = []
    for other, sim in pool:
        user = users.get(other.user_id)
        if user is None or not ranking.pair_allowed(viewer, other):
            continue
        if deps.is_blocked(db, user_id, other.user_id) or deps.has_pending(db, user_id, other.user_id):
            continue
        if not deps.teen_pair_allowed(db, user_id, other.user_id):  # adults and younger members meet through groups
            continue
        feats = ranking.features(viewer, other, sim)
        out.append((ranking.score(feats, w), other, user, feats))
    return out


def pair_features(db: Session, user_id: str, other_id: str) -> dict:
    a, b = get_fingerprint(db, user_id), get_fingerprint(db, other_id)
    if a is None or b is None:
        return {}
    return ranking.public_features(ranking.features(a, b))


def record_outcome(db: Session, user_id: str, other_id: str, kind: str) -> Outcome:
    if kind not in ranking.LABELS and kind != "unsave":
        raise BadRequest(f"unknown outcome {kind}")
    row = Outcome(user_id=user_id, other_id=other_id, kind=kind, features=pair_features(db, user_id, other_id))
    db.add(row)
    db.flush()
    ranking.maybe_retrain(db)
    return row


def _check_target(db: Session, user_id: str, other_id: str) -> None:
    if other_id == user_id:
        raise BadRequest("cannot act on yourself")
    users = _active_humans(db, [other_id])
    if other_id not in users or deps.is_blocked(db, user_id, other_id):
        raise NotFound("user not found")


def save(db: Session, user_id: str, other_id: str) -> None:
    _check_target(db, user_id, other_id)
    exists = db.execute(
        select(Saved).where(Saved.user_id == user_id, Saved.other_id == other_id)
    ).scalar_one_or_none()
    if exists is None:
        db.add(Saved(user_id=user_id, other_id=other_id))
        record_outcome(db, user_id, other_id, "save")


def skip(db: Session, user_id: str, other_id: str) -> None:
    _check_target(db, user_id, other_id)
    for row in db.execute(select(Saved).where(Saved.user_id == user_id, Saved.other_id == other_id)).scalars():
        db.delete(row)
    record_outcome(db, user_id, other_id, "skip")


def saved_list(db: Session, user_id: str) -> list[dict]:
    rows = db.execute(
        select(Saved).where(Saved.user_id == user_id).order_by(Saved.created_at.desc())
    ).scalars().all()
    blocked = deps.blocked_ids(db, user_id)
    users = _active_humans(db, [r.other_id for r in rows])
    viewer = get_fingerprint(db, user_id)
    out = []
    for r in rows:
        u = users.get(r.other_id)
        if u is None or r.other_id in blocked or deps.is_blocked(db, user_id, r.other_id):
            continue
        visible = deps.visible_profile(db, r.other_id, user_id)
        item = {"user_id": r.other_id, "display_name": u.display_name, "saved_at": r.created_at.isoformat(), "why": "",
                "headline": headline(visible), "fields": list((visible or {}).get("fields") or [])}
        other = get_fingerprint(db, r.other_id)
        if viewer is not None and other is not None:
            feats = ranking.features(viewer, other)
            item["why"] = ranking.why_line(viewer, other, feats, visible)
        out.append(item)
    return out


def _search_allowed(db: Session, viewer_id: str | None, other_id: str) -> bool:
    """Younger members are found only by other younger members and by adults who share a group with them. With no
    viewer given (older callers), younger members are left out: the protective default."""
    if not deps.is_minor(db, other_id):
        return True
    if viewer_id is None:
        return False
    return deps.teen_pair_allowed(db, viewer_id, other_id)


def search_people(db: Session, text: str, exclude_user_ids=(), limit: int = 20, viewer_id: str | None = None,
                  basis: str | None = None) -> list[dict]:
    """People search over fingerprints. `basis` picks the candidate vector (audit N4):
    - "public" (default when `viewer_id` is given): only what a signed-out stranger may see. Use it for text someone
      typed, so a query can never confirm a hidden attribute.
    - "matching" (default without a viewer): the fingerprint built from every field the member lets matching use;
      for queries the system builds from the asker's own profile (suggestions), like /matching/suggestions.
    The `why` line names only what `viewer_id` may see (no viewer: the public view)."""
    text = (text or "").strip()
    if not text:
        return []
    basis = basis or ("public" if viewer_id else "matching")
    column = Fingerprint.public_vector if basis == "public" else Fingerprint.vector
    qtoks = set(tokenize(text))
    excluded = set(exclude_user_ids)
    pool = nearest(
        db, Fingerprint, column, embed_one(text), k=limit * 3 + 10,
        where=[Fingerprint.user_id.not_in(excluded)] if excluded else [],
    )
    users = _active_humans(db, [fp.user_id for fp, _ in pool])
    out = []
    for fp, sim in pool:
        if fp.user_id not in users or sim <= 0 or not _search_allowed(db, viewer_id, fp.user_id):
            continue
        t = ranking.visible_terms(deps.visible_profile(db, fp.user_id, viewer_id))
        hits = [m for m in sorted(t["methods"] | t["topics"]) if qtoks & set(tokenize(m))]
        if not hits:
            hits = [k for k in (fp.keywords or []) if k in qtoks and k in t["tokens"]]
        why = f"Works with {', '.join(hits[:3])}" if hits else "Similar research description"
        out.append({"user_id": fp.user_id, "score": round(float(sim), 4), "why": why})
    return out[:limit]
