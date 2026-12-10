"""Pure scoring and selection for For you (no database, no engine): signals -> weighted sum -> multipliers -> a
greedy pick that keeps authors and topics varied. See params.py for every number and docs/feed/for-you-design.md."""
from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np

from ..ranking import parse_time
from .params import DEFAULT, Params

CONTENT_AUDIENCES = ("public", "unlisted")  # the only posts whose text is ever compared with anything


@dataclass
class Candidate:
    status: dict[str, Any]
    sources: set[str] = field(default_factory=set)
    viewer_read: bool = False  # the status was read with the viewer's own engine token
    author_user_id: str | None = None
    mine: bool = False
    follows_author: bool = False
    via_repost: bool = False  # reached the member's timeline as a repost by someone they follow
    connected: bool = False
    group_mate: bool = False
    shared_fields: list[str] = field(default_factory=list)
    match: float = 0.0  # research match between the viewer and the author (0..1), 0 when unknown or hidden
    embedding: Sequence[float] | None = None
    seen: bool = False
    signals: dict[str, float] = field(default_factory=dict)
    contributions: dict[str, float] = field(default_factory=dict)
    multipliers: dict[str, float] = field(default_factory=dict)
    base: float = 0.0
    score: float = 0.0

    @property
    def sid(self) -> str:
        return str(self.status.get("id"))

    @property
    def account_id(self) -> str:
        return str(self.status.get("account_id") or "")

    @property
    def in_network(self) -> bool:
        return self.mine or self.follows_author

    @property
    def visibility(self) -> str:
        return str(self.status.get("visibility") or "public")

    @property
    def reply_to(self) -> str | None:
        parent = self.status.get("in_reply_to_id") or self.status.get("in_reply_to")
        return str(parent) if parent else None

    @property
    def conversation(self) -> str:
        return self.reply_to or self.sid


@dataclass
class Taste:
    """The viewer's own vectors. All of it is the viewer's data; none of it is shown to anyone else."""
    interest: Sequence[float] | None = None  # research fingerprint
    questions: Sequence[Sequence[float]] = ()  # the open questions on their own profile
    more: Sequence[Sequence[float]] = ()  # posts they asked for more of (and liked/saved, if opted in)
    less: Sequence[Sequence[float]] = ()  # posts they marked "show less like this"
    less_authors: dict[str, int] = field(default_factory=dict)  # author user id -> times marked


def _unit_rows(vectors: Sequence[Sequence[float] | None], dim: int) -> np.ndarray:
    m = np.zeros((len(vectors), dim), dtype=np.float64)
    for i, v in enumerate(vectors):
        if v is not None and len(v) == dim:
            m[i] = np.asarray(v, dtype=np.float64)
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    np.divide(m, norms, out=m, where=norms > 0)
    return m


def _dim(cands: Sequence[Candidate], taste: Taste) -> int:
    for v in (taste.interest, *taste.questions, *taste.more, *taste.less, *(c.embedding for c in cands)):
        if v is not None and len(v):
            return len(v)
    return 0


def fresh_signal(created: Any, now: datetime, half_life_hours: float) -> float:
    dt = parse_time(created)
    if dt is None:
        return 0.0
    age_h = max((now - dt).total_seconds() / 3600.0, 0.0)
    return 0.5 ** (age_h / max(half_life_hours, 0.01))


def discussion_signal(status: dict[str, Any], scale: float) -> float:
    """Replies count most (Agora is for discussion), then reposts, then likes; log-scaled and capped at 1."""
    def n(k: str) -> float:
        try:
            return max(float(status.get(k) or 0), 0.0)
        except (TypeError, ValueError):
            return 0.0

    pts = 2.0 * n("replies") + 1.5 * n("reblogs") + n("favourites")
    return min(math.log1p(pts) / math.log1p(max(scale, 1.0)), 1.0)


_URL = re.compile(r"https?://\S+")


def is_question(text: Any) -> bool:
    """Does the post ask something? A question mark outside links."""
    return "?" in _URL.sub("", str(text or "")) or "\uff1f" in str(text or "")


def diversity_multiplier(decay: float, floor: float, k: float) -> float:
    """X's author diversity (xai-value-model/scoring.rs): 1 for an author's first post, decaying to `floor`."""
    return (1.0 - floor) * decay ** k + floor


def _ramp(x: float, start: float) -> float:
    return 0.0 if x <= start else min((x - start) / max(1.0 - start, 1e-9), 1.0)


def score(cands: Sequence[Candidate], taste: Taste, now: datetime, p: Params = DEFAULT) -> np.ndarray:
    """Fill signals, contributions, multipliers, base and score on every candidate (score here is before the
    selection-time diversity multipliers). returns the unit embedding matrix for `pick`."""
    dim = _dim(cands, taste)
    emb = _unit_rows([c.embedding if c.visibility in CONTENT_AUDIENCES else None for c in cands], dim) if dim \
        else np.zeros((len(cands), 0))
    has = emb.any(axis=1) if dim else np.zeros(len(cands), dtype=bool)

    def sims(vectors: Sequence[Sequence[float] | None]) -> np.ndarray:
        if not dim or not len(vectors) or not len(cands):
            return np.zeros((len(cands), 0))
        return emb @ _unit_rows(list(vectors), dim).T

    topic = sims([taste.interest] if taste.interest is not None else [])
    asked = sims(taste.questions)
    more = sims(taste.more)
    less = sims(taste.less)
    weights = p.weights()
    for i, c in enumerate(cands):
        t = float(topic[i, 0]) if topic.shape[1] and has[i] else 0.0
        if more.shape[1] and has[i]:
            top = np.sort(more[i])[::-1][: max(p.taste_top, 1)]
            m = float(np.clip(top, 0.0, None).mean())
        else:
            m = 0.0
        t = t if t >= p.sim_floor else 0.0
        a = float(asked[i].max()) if asked.shape[1] and has[i] else 0.0
        sig = {
            "answers": a if a >= p.sim_floor else 0.0,
            "asks": t if is_question(c.status.get("text")) else 0.0,
            "match": c.match if c.match >= p.sim_floor else 0.0,
            "topic": t,
            "taste": m if m >= p.sim_floor else 0.0,
            "follow": 1.0 if c.follows_author else 0.0,
            "tie": max(p.tie_connection if c.connected else 0.0, p.tie_group if c.group_mate else 0.0),
            "field": 1.0 if c.shared_fields else 0.0,
            "fresh": fresh_signal(c.status.get("created_at"), now, p.fresh_half_life_hours),
            "discussion": discussion_signal(c.status, p.discussion_scale),
        }
        c.signals = sig
        c.contributions = {k: weights[k] * min(max(v, 0.0), 1.0) for k, v in sig.items()}
        c.base = sum(c.contributions.values())
        mult: dict[str, float] = {}
        if not c.in_network:
            mult["out_of_network"] = p.out_of_network
        if c.seen:
            mult["seen"] = p.seen
        worst = float(less[i].max()) if less.shape[1] and has[i] else 0.0
        by_author = taste.less_authors.get(c.author_user_id or "", 0)
        less_mult = (1.0 - p.less_strength * _ramp(worst, p.less_threshold)) * max(
            p.less_author_decay ** by_author, p.less_author_floor if by_author else 1.0)
        if less_mult < 1.0:
            mult["less"] = less_mult
        c.multipliers = mult
        c.score = c.base * math.prod(mult.values())
    return emb


def pick(cands: Sequence[Candidate], emb: np.ndarray, limit: int, p: Params = DEFAULT) -> list[Candidate]:
    """Greedy pick: at each step take the candidate with the best score after the author-repeat and same-topic
    multipliers, given what is already chosen. One post per conversation. Deterministic (ties: newer id first)."""
    n = len(cands)
    if n == 0 or limit <= 0:
        return []
    base = np.array([c.score for c in cands], dtype=np.float64)
    sim = emb @ emb.T if emb.shape[1] else np.zeros((n, n))
    max_sim = np.zeros(n)
    authors = [c.account_id for c in cands]
    author_count: dict[str, int] = {}
    alive = np.ones(n, dtype=bool)
    order = sorted(range(n), key=lambda i: (cands[i].sid,), reverse=True)  # tie-break: newer first
    rank_pos = np.zeros(n)
    for pos, i in enumerate(order):
        rank_pos[i] = pos
    chosen: list[Candidate] = []
    while len(chosen) < limit and alive.any():
        a_mult = np.array([diversity_multiplier(p.author_decay, p.author_floor, author_count.get(a, 0)) for a in authors])
        r_mult = 1.0 - p.redundancy_strength * np.clip((max_sim - p.redundancy_start) / max(1.0 - p.redundancy_start, 1e-9), 0.0, 1.0)
        adj = np.where(alive, base * a_mult * r_mult, -np.inf)
        best = float(adj.max())
        ties = np.flatnonzero(adj == best)
        i = int(min(ties, key=lambda j: rank_pos[j]))
        c = cands[i]
        if a_mult[i] < 1.0:
            c.multipliers["author_repeat"] = float(a_mult[i])
        if r_mult[i] < 1.0:
            c.multipliers["redundancy"] = float(r_mult[i])
        c.score = best
        chosen.append(c)
        author_count[authors[i]] = author_count.get(authors[i], 0) + 1
        alive[i] = False
        for j in np.flatnonzero(alive):
            if cands[j].conversation == c.conversation:  # the parent, or another reply to the same post
                alive[j] = False
        if emb.shape[1]:
            max_sim = np.maximum(max_sim, sim[:, i])
    return chosen
