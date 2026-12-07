"""One search across people, groups, posts, papers and the viewer's own chats."""
from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Any

from sqlalchemy.orm import Session

from agora.core.errors import NotFound
from agora.core.models import User

from . import content, people
from .deps import lazy, log

TYPES = ("people", "groups", "posts", "papers", "messages")
MIN_QUERY, MAX_QUERY = 2, 200
PER_TYPE_IN_ALL = 5
RATE_LIMIT, RATE_WINDOW_S = 60, 60

_local_hits: dict[str, deque[float]] = defaultdict(deque)


def allow(db: Session, user_id: str) -> bool:
    """Gentle per-member limit: moderation's DB-backed window when present, else an in-process one."""
    mod = lazy("moderation.api")
    fn = getattr(mod, "allow_action", None) if mod else None
    if fn is not None:
        try:
            return bool(fn(db, user_id, "search", RATE_LIMIT, RATE_WINDOW_S))
        except Exception:  # noqa: BLE001
            log.warning("search: shared rate limit unavailable, using the local one")
    now = time.monotonic()
    hits = _local_hits[user_id]
    while hits and hits[0] < now - RATE_WINDOW_S:
        hits.popleft()
    if len(hits) >= RATE_LIMIT:
        return False
    hits.append(now)
    return True


def _run(db: Session, viewer: User, kind: str, q: str, limit: int) -> list[dict[str, Any]]:
    if kind == "people":
        return people.search_people(db, viewer.id, q, limit)
    if kind == "groups":
        return people.search_groups(db, viewer.id, q, limit)
    if kind == "posts":
        return content.search_posts(db, viewer, q, limit)
    if kind == "papers":
        return content.search_papers(db, viewer.id, q, limit)
    return content.search_messages(db, viewer, q, limit)


def normalize_query(q: str | None) -> str:
    return " ".join((q or "").split())[:MAX_QUERY]


def search(db: Session, viewer_id: str, q: str | None, kind: str = "all", limit: int = 20) -> dict[str, Any]:
    """{query, type, results: [{type, id, title, snippet, url, score, ...}], counts: {type: n}, unavailable: {type: why}}.
    For type "all" each type contributes at most PER_TYPE_IN_ALL results, best first."""
    viewer = db.get(User, viewer_id)
    if viewer is None:
        raise NotFound("user not found")
    query = normalize_query(q)
    kinds = TYPES if kind == "all" else (kind,)
    out: dict[str, Any] = {"query": query, "type": kind, "results": [], "counts": {k: 0 for k in kinds}, "unavailable": {}}
    if len(query) < MIN_QUERY:
        return out
    per_type = min(limit, PER_TYPE_IN_ALL) if kind == "all" else limit
    results: list[dict[str, Any]] = []
    for k in kinds:
        try:
            found = _run(db, viewer, k, query, per_type)
        except content.Unavailable as exc:
            out["unavailable"][k] = str(exc)
            continue
        out["counts"][k] = len(found)
        results.extend(found)
    results.sort(key=lambda r: -r["score"])
    out["results"] = results if kind != "all" else results[: per_type * len(TYPES)]
    # Least data in logs: counts only, never the query or who searched.
    log.info("search type=%s results=%d", kind, len(out["results"]))
    return out
