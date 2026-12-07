"""Pure scoring for the launch "For You" ranker (x-algorithm shape: candidates -> weighted sum -> safety filters)."""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class Weights:
    similarity: float = 3.0
    recency: float = 1.5
    engagement: float = 1.0
    in_network: float = 0.8
    recency_half_life_hours: float = 12.0
    engagement_scale: float = 20.0  # engagement points at which the signal saturates near 1
    author_decay: float = 0.6  # multiplier applied per earlier post by the same author


@dataclass
class Candidate:
    status: dict[str, Any]
    in_network: bool
    embedding: Sequence[float] | None = None
    score: float = 0.0
    signals: dict[str, float] = field(default_factory=dict)


def parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))  # noqa: FURB162
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    return None


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def recency_signal(created: Any, now: datetime, half_life_hours: float) -> float:
    dt = parse_time(created)
    if dt is None:
        return 0.0
    age_h = max((now - dt).total_seconds() / 3600.0, 0.0)
    return 0.5 ** (age_h / max(half_life_hours, 0.01))


def engagement_signal(status: dict[str, Any], scale: float) -> float:
    pts = (
        float(status.get("favourites") or 0)
        + 2.0 * float(status.get("reblogs") or 0)
        + 1.5 * float(status.get("replies") or 0)
    )
    return min(math.log1p(pts) / math.log1p(max(scale, 1.0)), 1.0)


def score_candidate(c: Candidate, viewer_vec: Sequence[float] | None, now: datetime, w: Weights) -> Candidate:
    sim = max(cosine(viewer_vec, c.embedding), 0.0) if viewer_vec and c.embedding else 0.0
    sig = {
        "similarity": sim,
        "recency": recency_signal(c.status.get("created_at"), now, w.recency_half_life_hours),
        "engagement": engagement_signal(c.status, w.engagement_scale),
        "in_network": 1.0 if c.in_network else 0.0,
    }
    c.signals = sig
    c.score = (
        w.similarity * sig["similarity"] + w.recency * sig["recency"]
        + w.engagement * sig["engagement"] + w.in_network * sig["in_network"]
    )
    return c


def safety_ok(c: Candidate, viewer_account: str | None, blocked_accounts: set[str]) -> bool:
    s = c.status
    if s.get("account_id") in blocked_accounts:
        return False
    if not c.in_network:
        if s.get("visibility", "public") != "public":
            return False
        if viewer_account and s.get("account_id") == viewer_account:
            return False
    return bool(s.get("text", "").strip()) or c.in_network


def rank(
    candidates: Sequence[Candidate], viewer_vec: Sequence[float] | None, now: datetime, viewer_account: str | None,
    blocked_accounts: set[str], w: Weights | None = None, limit: int = 40,
) -> list[Candidate]:
    """Score, filter, apply author diversity, return the top `limit`. With no viewer vector similarity is 0 (recency wins)."""
    w = w or Weights()
    seen: set[str] = set()
    scored: list[Candidate] = []
    for c in candidates:
        sid = str(c.status.get("id"))
        if sid in seen or not safety_ok(c, viewer_account, blocked_accounts):
            continue
        seen.add(sid)
        scored.append(score_candidate(c, viewer_vec, now, w))
    scored.sort(key=lambda c: c.score, reverse=True)
    counts: dict[str, int] = {}
    for c in scored:
        a = str(c.status.get("account_id"))
        c.score *= w.author_decay ** counts.get(a, 0)
        counts[a] = counts.get(a, 0) + 1
    scored.sort(key=lambda c: c.score, reverse=True)
    return scored[:limit]
