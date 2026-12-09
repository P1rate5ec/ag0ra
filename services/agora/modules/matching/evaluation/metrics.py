"""Ranking metrics (binary relevance), per-query bootstrap and the cluster bootstrap used as the headline interval."""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

import numpy as np


def recall_at(ranked: Sequence[str], positives: set[str], k: int) -> float:
    """Share of the positives found in the first k (denominator = all positives, so it is < 1 when |P| > k)."""
    if not positives:
        return 0.0
    return len(set(ranked[:k]) & positives) / len(positives)


def reciprocal_rank(ranked: Sequence[str], positives: set[str]) -> float:
    for i, x in enumerate(ranked, start=1):
        if x in positives:
            return 1.0 / i
    return 0.0


def ndcg_at(ranked: Sequence[str], positives: set[str], k: int) -> float:
    if not positives:
        return 0.0
    dcg = sum(1.0 / math.log2(i + 1) for i, x in enumerate(ranked[:k], start=1) if x in positives)
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(positives), k) + 1))
    return dcg / ideal


def mean(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def _percentile(sorted_xs: list[float], q: float) -> float:
    if not sorted_xs:
        return float("nan")
    pos = q * (len(sorted_xs) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_xs[lo] + (sorted_xs[hi] - sorted_xs[lo]) * (pos - lo)


def bootstrap_ci(values: Sequence[float], reps: int = 1000, seed: int = 0, alpha: float = 0.05) -> dict[str, float]:
    """Mean and percentile bootstrap interval, resampling queries with replacement. Deterministic for a seed."""
    n = len(values)
    if n == 0:
        return {"mean": float("nan"), "lo": float("nan"), "hi": float("nan"), "n": 0}
    arr = np.asarray(values, dtype=float)
    idx = np.random.default_rng(seed).integers(0, n, size=(max(1, reps), n))
    means = sorted(float(x) for x in arr[idx].mean(axis=1))
    return {"mean": float(arr.mean()), "lo": _percentile(means, alpha / 2), "hi": _percentile(means, 1 - alpha / 2),
            "n": n}


def cluster_labels(queries: Sequence[str], edges: Iterable[tuple[str, str]]) -> list[int]:
    """Cluster id per query: connected components of the graph whose edges are the given author pairs.

    Why this unit: a positive pair (a, b) is one event scored from both sides (a's query and b's query), a paper
    with k small-team authors yields a clique of pairs, and a shared positive links the queries that retrieve it.
    All of those queries are dependent, so they must be resampled together; resampling single queries (or even
    unordered pairs) would treat them as independent and make the interval too narrow. Components are the coarsest
    natural unit and the conservative one: when the graph is one big component the interval honestly becomes
    degenerate (reported through `n_clusters`) instead of falsely tight."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    ids: dict[str, int] = {}
    return [ids.setdefault(find(q), len(ids)) for q in queries]


def cluster_bootstrap_ci(values: Sequence[float], clusters: Sequence[int], reps: int = 1000, seed: int = 0,
                         alpha: float = 0.05) -> dict[str, float]:
    """Mean and percentile interval from resampling CLUSTERS with replacement (the statistic is the mean over all
    queries in the drawn clusters, so larger clusters weigh more, as in the observed mean). `lo`/`hi` are the
    cluster interval (the headline); `lo_query`/`hi_query` are the old per-query interval, kept for comparison
    only: it treats dependent queries as independent and is too narrow."""
    n = len(values)
    if n != len(clusters):
        raise ValueError("one cluster label per value")
    out = bootstrap_ci(values, reps=reps, seed=seed, alpha=alpha)
    if n == 0:
        return {**out, "lo_query": out["lo"], "hi_query": out["hi"], "n_clusters": 0}
    arr = np.asarray(values, dtype=float)
    _, inv = np.unique(np.asarray(clusters), return_inverse=True)
    g = int(inv.max()) + 1
    sums = np.bincount(inv, weights=arr, minlength=g)
    cnts = np.bincount(inv, minlength=g).astype(float)
    idx = np.random.default_rng(seed + 1).integers(0, g, size=(max(1, reps), g))
    means = sorted(float(x) for x in sums[idx].sum(axis=1) / cnts[idx].sum(axis=1))
    return {"mean": out["mean"], "lo": _percentile(means, alpha / 2), "hi": _percentile(means, 1 - alpha / 2),
            "n": n, "n_clusters": g, "lo_query": out["lo"], "hi_query": out["hi"]}


def paired_bootstrap(a: Sequence[float], b: Sequence[float], reps: int = 1000, seed: int = 0,
                     alpha: float = 0.05, clusters: Sequence[int] | None = None) -> dict[str, float]:
    """Interval for mean(a - b) over the same queries (a and b aligned by query); cluster bootstrap when
    `clusters` is given."""
    if len(a) != len(b):
        raise ValueError("paired bootstrap needs aligned per-query values")
    diff = [x - y for x, y in zip(a, b, strict=True)]
    if clusters is not None:
        return cluster_bootstrap_ci(diff, clusters, reps=reps, seed=seed, alpha=alpha)
    return bootstrap_ci(diff, reps=reps, seed=seed, alpha=alpha)


def summarize(per_query: dict[str, list[float]], reps: int, seed: int,
              clusters: Sequence[int] | None = None) -> dict[str, dict[str, float]]:
    if clusters is None:
        return {m: bootstrap_ci(vals, reps=reps, seed=seed) for m, vals in per_query.items()}
    return {m: cluster_bootstrap_ci(vals, clusters, reps=reps, seed=seed) for m, vals in per_query.items()}
