"""Pure Bradley-Terry fit (MM algorithm, ties count half a win each way) with bootstrap uncertainty."""
from __future__ import annotations

import math
import random
from collections.abc import Sequence

Vote = tuple[str, str, float]  # (a, b, outcome for a: 1 win, 0 loss, 0.5 tie)


def fit(votes: Sequence[Vote], iters: int = 200, prior: float = 1.0) -> dict[str, float]:
    """Strengths on an Elo-like scale (400*log10, mean 1000). A weak prior (one virtual tie against a
    reference player) keeps unbeaten/winless models finite."""
    players = sorted({p for a, b, _ in votes for p in (a, b)})
    if not players:
        return {}
    w = dict.fromkeys(players, 0.0)
    pairs: dict[tuple[str, str], int] = {}
    for a, b, s in votes:
        w[a] += s
        w[b] += 1 - s
        key = (a, b) if a < b else (b, a)
        pairs[key] = pairs.get(key, 0) + 1
    p = dict.fromkeys(players, 1.0)
    for _ in range(iters):
        new = {}
        for i in players:
            denom = prior * 2 / (p[i] + 1.0)
            for (x, y), n in pairs.items():
                if i == x:
                    denom += n / (p[i] + p[y])
                elif i == y:
                    denom += n / (p[i] + p[x])
            new[i] = (w[i] + prior) / denom
        g = math.exp(sum(math.log(v) for v in new.values()) / len(new))
        p = {k: v / g for k, v in new.items()}
    return {k: 1000 + 400 * math.log10(v) for k, v in p.items()}


def bootstrap(votes: Sequence[Vote], n: int = 200, seed: int = 3) -> dict[str, tuple[float, float]]:
    rng = random.Random(seed)
    samples: dict[str, list[float]] = {}
    for _ in range(n):
        res = fit([rng.choice(votes) for _ in votes], iters=60) if votes else {}
        for k, v in res.items():
            samples.setdefault(k, []).append(v)
    out = {}
    for k, vals in samples.items():
        vals.sort()
        out[k] = (vals[int(0.025 * len(vals))], vals[min(len(vals) - 1, int(0.975 * len(vals)))])
    return out
