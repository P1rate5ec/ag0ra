"""Pure, deterministic loop finding over plain dataclasses (tested on fixtures)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from agora.core.db import cosine

BAND_ORDER = {"S": 0, "M": 1, "L": 2}
MIN_SCORE = 0.2


@dataclass(frozen=True)
class Node:
    id: str
    user_id: str
    category: str = "skill"
    tags: frozenset[str] = frozenset()
    hours: float = 1.0
    band: str = "S"
    region: str = ""
    remote_ok: bool = True
    vec: tuple[float, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Edge:
    giver: str
    receiver: str
    offer: str
    need: str
    score: float
    band_gap: int


@dataclass
class Loop:
    edges: list[Edge]
    score: float

    @property
    def users(self) -> list[str]:
        return [e.giver for e in self.edges]


def band_for(hours: float) -> str:
    return "S" if hours <= 2 else "M" if hours <= 8 else "L"


def edge_score(offer: Node, need: Node) -> float | None:
    """None = a hard constraint fails."""
    if offer.user_id == need.user_id:
        return None
    if offer.category != need.category and "other" not in (offer.category, need.category):
        return None
    if not (need.remote_ok and offer.remote_ok) and offer.region != need.region:
        return None
    if offer.hours < need.hours:
        return None
    gap = BAND_ORDER[offer.band] - BAND_ORDER[need.band]
    if gap > 1:
        return None
    sim = max(0.0, cosine(offer.vec, need.vec)) if offer.vec and need.vec else 0.0
    union = offer.tags | need.tags
    jac = len(offer.tags & need.tags) / len(union) if union else 0.0
    score = 0.7 * sim + 0.3 * jac
    return score if score >= MIN_SCORE else None


def build_edges(offers: list[Node], needs: list[Node], blocked: Callable[[str, str], bool]) -> list[Edge]:
    edges: list[Edge] = []
    for o in sorted(offers, key=lambda n: n.id):
        for n in sorted(needs, key=lambda n: n.id):
            s = edge_score(o, n)
            if s is None or blocked(o.user_id, n.user_id):
                continue
            edges.append(Edge(o.user_id, n.user_id, o.id, n.id, round(s, 6), BAND_ORDER[o.band] - BAND_ORDER[n.band]))
    return edges


def _loop_score(es: list[Edge]) -> float:
    avg = sum(e.score for e in es) / len(es)
    gaps = [e.band_gap for e in es]
    balance = 1.0 - (max(gaps) - min(gaps)) / 3.0 - 0.1 * sum(1 for g in gaps if g > 0)
    return avg * max(0.2, balance) + (0.15 if len(es) == 3 else 0.0)


def candidate_loops(edges: list[Edge]) -> list[Loop]:
    by_giver: dict[str, list[Edge]] = {}
    for e in edges:
        by_giver.setdefault(e.giver, []).append(e)
    seen: set[tuple[tuple[str, str], ...]] = set()
    out: list[Loop] = []
    for e1 in edges:
        a, b = e1.giver, e1.receiver
        for e2 in by_giver.get(b, []):
            c = e2.receiver
            if c == a:  # 2-cycle: e1 a->b, e2 b->a
                key = tuple(sorted(((e1.offer, e1.need), (e2.offer, e2.need))))
                if key not in seen and e1.offer != e2.offer:
                    seen.add(key)
                    out.append(Loop([e1, e2], _loop_score([e1, e2])))
                continue
            if c == b:
                continue
            for e3 in by_giver.get(c, []):
                if e3.receiver != a:
                    continue
                key = tuple(sorted(((e1.offer, e1.need), (e2.offer, e2.need), (e3.offer, e3.need))))
                if key in seen:
                    continue
                seen.add(key)
                out.append(Loop([e1, e2, e3], _loop_score([e1, e2, e3])))
    out.sort(key=lambda lp: (-lp.score, tuple((e.offer, e.need) for e in lp.edges)))
    return out


def select_loops(edges: list[Edge]) -> list[Loop]:
    """Greedy, deterministic: best loops first, each offer, need and user used at most once per run."""
    cands = candidate_loops(edges)
    chosen: list[Loop] = []
    used: set[str] = set()
    for size_pass in (3, 2):
        for lp in cands:
            if len(lp.edges) != size_pass:
                continue
            items = {x for e in lp.edges for x in (e.offer, e.need)} | {f"u:{u}" for u in lp.users}
            if items & used:
                continue
            used |= items
            chosen.append(lp)
    return chosen
