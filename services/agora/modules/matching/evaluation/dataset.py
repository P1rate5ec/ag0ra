"""Evaluation dataset and the leakage-safe temporal split.

A dataset is JSON: ``{"meta": {...}, "authors": [{"id", "keys", "works": [work, ...]}]}``. A work has the shape
`integrations.api.works_for` returns (title, abstract, doi, year, topics=[{"name", "field"}], coauthor_keys) plus
an ``id`` (OpenAlex work id). ``keys`` are every key under which the author can appear in a work's
``coauthor_keys`` (the OpenAlex client writes the ORCID iD when there is one, else the OpenAlex author id).

Split rules (see docs/matching-evaluation.md):
- Only works dated strictly before ``cutoff`` (a publication year) feed any fingerprint. Undated works are dropped.
- Prior co-authors: anyone who shares a work with the author before the cut-off, in any team size, either side's
  record, or the same work id in both pre-cut-off lists (catches truncated author lists). They are never positives.
- Positives: authors first co-written with in ``[cutoff, cutoff + horizon)``, on works with at most ``max_team``
  authors (consortium papers say little about who should meet), minus prior co-authors.
- Authors flagged ``history_complete: false`` (the builder could not fetch every work) are removed from the pool
  entirely, as queries and as candidates/positives; they are counted in the report.
- A positive without any pre-cut-off work has no fingerprint and cannot be ranked by anything: it is counted as
  ``unreachable`` and left out, so all systems are scored on the same positives.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Author:
    id: str
    keys: frozenset[str]
    works: list[dict[str, Any]]
    # Completeness of the fetched history (real data): None = not recorded (synthetic / older files).
    n_works_fetched: int | None = None
    n_works_total: int | None = None
    history_complete: bool | None = None


@dataclass
class Dataset:
    meta: dict[str, Any]
    authors: list[Author]

    @property
    def synthetic(self) -> bool:
        return bool(self.meta.get("synthetic"))


def load_dataset(path: str | Path) -> Dataset:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return dataset_from_dict(raw)


def dataset_from_dict(raw: dict[str, Any]) -> Dataset:
    authors = []
    for a in raw.get("authors") or []:
        aid = str(a["id"])
        keys = frozenset({aid, *(str(k) for k in a.get("keys") or [] if k)})
        authors.append(Author(id=aid, keys=keys, works=list(a.get("works") or []),
                              n_works_fetched=a.get("n_works_fetched"), n_works_total=a.get("n_works_total"),
                              history_complete=a.get("history_complete")))
    return Dataset(meta=dict(raw.get("meta") or {}), authors=authors)


def dataset_to_dict(ds: Dataset) -> dict[str, Any]:
    out = []
    for a in ds.authors:
        d: dict[str, Any] = {"id": a.id, "keys": sorted(a.keys), "works": a.works}
        for k in ("n_works_fetched", "n_works_total", "history_complete"):
            if getattr(a, k) is not None:
                d[k] = getattr(a, k)
        out.append(d)
    return {"meta": ds.meta, "authors": out}


def save_dataset(ds: Dataset, path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(dataset_to_dict(ds), ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _year(w: dict[str, Any]) -> int | None:
    y = w.get("year")
    try:
        return int(y) if y is not None else None
    except (TypeError, ValueError):
        return None


def _work_key(w: dict[str, Any]) -> str | None:
    return str(w.get("id") or w.get("external_id") or w.get("doi") or "") or None


def integrations_order(works: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The order `integrations.service.list_works` returns (year desc, nulls last, then title); production keeps
    the first `fingerprint.MAX_WORKS` of it, so the harness must hand works over in the same order."""
    return sorted(works, key=lambda w: (-(_year(w) or -10**6), str(w.get("title") or "")))


def primary_field(works: list[dict[str, Any]]) -> str:
    """Most frequent field of each work's first (primary) topic; ties alphabetical; "" when unknown."""
    c: Counter[str] = Counter()
    for w in works:
        topics = [t for t in (w.get("topics") or []) if isinstance(t, dict) and t.get("field")]
        if topics:
            c[str(topics[0]["field"])] += 1
    if not c:
        return ""
    best = max(c.values())
    return min(f for f, n in c.items() if n == best)


@dataclass
class Split:
    cutoff: int
    horizon: int
    max_team: int
    min_pre_works: int
    pre_works: dict[str, list[dict[str, Any]]]
    candidates: list[str]
    queries: list[str]
    positives: dict[str, set[str]]
    prior: dict[str, set[str]]
    top_field: dict[str, str]
    stats: dict[str, Any] = field(default_factory=dict)


def temporal_split(ds: Dataset, cutoff: int, horizon: int = 2, max_team: int = 25, min_pre_works: int = 2) -> Split:
    # An author whose history is known to be incomplete is out of the pool altogether (not a query, not a candidate,
    # not a positive): a missing pre-cut-off work can hide a prior co-author and turn a known collaborator into a
    # "first-time" positive.
    excluded = sum(1 for a in ds.authors if a.history_complete is False)
    unknown = sum(1 for a in ds.authors if a.history_complete is None)
    n_all = len(ds.authors)
    ds = Dataset(meta=ds.meta, authors=[a for a in ds.authors if a.history_complete is not False])
    by_key: dict[str, str] = {}
    for a in ds.authors:
        for k in a.keys:
            by_key.setdefault(k, a.id)
    ids = {a.id for a in ds.authors}

    pre: dict[str, list[dict[str, Any]]] = {}
    prior: dict[str, set[str]] = defaultdict(set)
    future: dict[str, set[str]] = defaultdict(set)
    out_of_pool: dict[str, set[str]] = defaultdict(set)
    holders: dict[str, set[str]] = defaultdict(set)  # pre-cut-off work id -> authors whose list has it
    undated = large_skipped = 0
    for a in ds.authors:
        pre[a.id] = []
        for w in a.works:
            y = _year(w)
            if y is None:
                undated += 1
                continue
            keys = [str(k) for k in (w.get("coauthor_keys") or [])]
            others = {by_key[k] for k in keys if k in by_key} - {a.id}
            if y < cutoff:
                pre[a.id].append(w)
                if (wk := _work_key(w)) is not None:
                    holders[wk].add(a.id)
                for o in others:
                    prior[a.id].add(o)
                    prior[o].add(a.id)
            elif y < cutoff + horizon:
                if len(keys) > max_team:
                    large_skipped += 1
                    continue
                for o in others:
                    future[a.id].add(o)
                    future[o].add(a.id)
                out_of_pool[a.id] |= {k for k in keys if k not in by_key}
    shared_work_pairs = 0
    for members in holders.values():
        for x in members:
            new = members - {x} - prior[x]
            shared_work_pairs += len(new)
            prior[x] |= members - {x}

    candidates = sorted(a for a in ids if pre[a])
    cand_set = set(candidates)
    positives: dict[str, set[str]] = {}
    unreachable = 0
    for a in candidates:
        new = future.get(a, set()) - prior.get(a, set()) - {a}
        unreachable += len(new - cand_set)
        positives[a] = new & cand_set
    queries = sorted(a for a in candidates if positives[a] and len(pre[a]) >= min_pre_works)
    stats = {
        "n_authors": n_all,
        "n_authors_excluded_incomplete_history": excluded,
        "n_authors_history_not_recorded": unknown,
        "n_candidates": len(candidates),
        "n_queries": len(queries),
        "n_positive_pairs": sum(len(positives[q]) for q in queries),
        "n_prior_pairs_of_queries": sum(len(prior.get(q, set()) & cand_set) for q in queries),
        "n_undated_works_dropped": undated,
        "n_large_team_future_works_skipped": large_skipped,
        "n_unreachable_positives": unreachable,
        "n_prior_pairs_found_only_by_shared_work_id": shared_work_pairs // 2,
        "n_out_of_pool_future_coauthor_keys": sum(len(out_of_pool[q]) for q in queries),
    }
    return Split(cutoff=cutoff, horizon=horizon, max_team=max_team, min_pre_works=min_pre_works,
                 pre_works={a: integrations_order(ws) for a, ws in pre.items()}, candidates=candidates,
                 queries=queries, positives={q: positives[q] for q in queries},
                 prior={a: set(prior.get(a, set())) & cand_set for a in candidates},
                 top_field={a: primary_field(pre[a]) for a in candidates}, stats=stats)
