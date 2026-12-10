"""Score the production path and the baselines on one split; returns a JSON-ready result dict."""
from __future__ import annotations

import random
import statistics
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from agora.core.embeddings import Embedder

from .. import ranking
from .dataset import Dataset, Split, temporal_split
from .harness import ProductionRun, run_production
from .metrics import cluster_labels, ndcg_at, paired_bootstrap, recall_at, reciprocal_rank, summarize

METRICS = ("recall@10", "recall@20", "mrr", "ndcg@10")
RANDOM_REPEATS = 20

LIMITS = [
    ("Co-authorship is a proxy for 'these two should meet'. People who would benefit from meeting but never co-write "
    "are counted as misses, and some co-authorships come from shared labs or consortia rather than shared ideas."),
    ("It cannot measure serendipitous cross-field matches, which are the product's point: those pairs rarely "
    "co-author within two years, so a system that finds them well can still score low here."),
    ("Authors are represented by imported works only (empty profiles, default ranking weights, no learned weights, "
    "no blocks/goals/languages): profile text, outcomes and hard rules of real members are not exercised."),
    ("Only co-authors inside the sampled pool can be positives; co-authors outside it are invisible (see "
    "n_out_of_pool_future_coauthor_keys). Results depend on the slice and on the pool size reported here."),
    ("Histories: authors whose OpenAlex history could not be fetched completely (the builder's hard limit, or a "
    "count mismatch) are excluded as queries and as positives, so very prolific authors are under-represented. "
    "Without this exclusion a missing pre-cut-off work could hide a prior co-author and count a known "
    "collaborator as a first-time positive (see n_authors_excluded_incomplete_history)."),
    ("Selection: evaluated authors are chosen from works dated before the cut-off only, so the held-out window "
    "does not decide who is evaluated; the pool is still a dense slice of one or two topics."),
    ("Intervals are a cluster bootstrap (queries linked by positive pairs are resampled together). It removes the "
    "double counting of each pair, but not the dependence from the one shared candidate pool, so intervals are "
    "still somewhat optimistic; with few clusters they are wide and unstable (n_clusters is reported)."),
    ("OpenAlex topic labels are assigned retrospectively by OpenAlex's own classifier; a small leakage through "
    "labels of pre-cut-off works cannot be ruled out."),
    "Design-partner ratings of real suggestions are still needed before calling matching good.",
]


@dataclass
class System:
    name: str
    kind: str  # "production" | "baseline"
    embedder: Embedder | None = None
    model: str = ""
    dim: int | None = None
    unavailable: str = ""  # reason, when the system could not run


def _per_query(lists: dict[str, list[str]], positives: dict[str, set[str]], queries: list[str]) -> dict[str, list]:
    return {"recall@10": [recall_at(lists[q], positives[q], 10) for q in queries],
            "recall@20": [recall_at(lists[q], positives[q], 20) for q in queries],
            "mrr": [reciprocal_rank(lists[q], positives[q]) for q in queries],
            "ndcg@10": [ndcg_at(lists[q], positives[q], 10) for q in queries]}


def production_per_query(run: ProductionRun, positives: dict[str, set[str]], queries: list[str]) -> dict[str, list]:
    """@10 metrics from the limit=10 call and recall@20 from the limit=20 call (exactly what a member is shown);
    MRR from the limit=<all> call (the whole re-ranked list)."""
    return {"recall@10": [recall_at(run.top[q][10], positives[q], 10) for q in queries],
            "recall@20": [recall_at(run.top[q][20], positives[q], 20) for q in queries],
            "mrr": [reciprocal_rank(run.full[q], positives[q]) for q in queries],
            "ndcg@10": [ndcg_at(run.top[q][10], positives[q], 10) for q in queries]}


def _random_lists(split: Split, queries: list[str], cands: dict[str, list[str]], seed: int, rep: int,
                  same_field: bool) -> dict[str, list[str]]:
    out = {}
    for q in queries:
        rng = random.Random(f"{seed}:{rep}:{q}")
        pool = list(cands[q])
        rng.shuffle(pool)
        if same_field and split.top_field.get(q):
            f = split.top_field[q]
            pool = [c for c in pool if split.top_field.get(c) == f] + [c for c in pool if split.top_field.get(c) != f]
        out[q] = pool
    return out


def baseline_per_query(split: Split, queries: list[str], cands: dict[str, list[str]], positives: dict[str, set[str]],
                       seed: int, same_field: bool) -> dict[str, list[float]]:
    """Expected metrics of a random order (same-field first when asked), averaged over RANDOM_REPEATS orders."""
    acc: dict[str, list[float]] = {m: [0.0] * len(queries) for m in METRICS}
    for rep in range(RANDOM_REPEATS):
        vals = _per_query(_random_lists(split, queries, cands, seed, rep, same_field), positives, queries)
        for m in METRICS:
            acc[m] = [a + v / RANDOM_REPEATS for a, v in zip(acc[m], vals[m], strict=True)]
    return acc


def _breakdowns(split: Split, queries: list[str], vals: dict[str, list[float]],
                lists: list[Callable[[str], list[str]]], positives: dict[str, set[str]], reps: int,
                seed: int, clusters: list[int]) -> dict[str, Any]:
    """Per query field, and recall@10 split by same-field vs cross-field positives (averaged over `lists`, which
    holds one ranking per random repeat for baselines and the single production ranking otherwise)."""
    by_field: dict[str, list[int]] = {}
    for i, q in enumerate(queries):
        by_field.setdefault(split.top_field.get(q) or "(unknown)", []).append(i)
    per_field = {f: summarize({m: [vals[m][i] for i in idx] for m in METRICS}, reps, seed,
                           [clusters[i] for i in idx])
                 for f, idx in sorted(by_field.items())}
    kinds: dict[str, dict[str, list[float]]] = {"same_field_positives": {"recall@10": []},
                                                 "cross_field_positives": {"recall@10": []}}
    kind_clusters: dict[str, list[int]] = {k: [] for k in kinds}
    for q, cl in zip(queries, clusters, strict=True):
        same = {p for p in positives[q] if split.top_field.get(p) == split.top_field.get(q)}
        for name, sub in (("same_field_positives", same), ("cross_field_positives", positives[q] - same)):
            if sub:
                kinds[name]["recall@10"].append(sum(recall_at(rank(q), sub, 10) for rank in lists) / len(lists))
                kind_clusters[name].append(cl)
    return {"per_field": per_field,
            "by_positive_kind": {k: summarize(v, reps, seed, kind_clusters[k]) for k, v in kinds.items()}}


def _dist(xs: list[int]) -> dict[str, float]:
    if not xs:
        return {"min": 0, "median": 0, "mean": 0, "max": 0}
    return {"min": min(xs), "median": statistics.median(xs), "mean": round(statistics.fmean(xs), 2), "max": max(xs)}


def evaluate(ds: Dataset, systems: list[System], cutoff: int, horizon: int = 2, max_team: int = 25,
             min_pre_works: int = 2, reps: int = 1000, seed: int = 0, max_queries: int | None = None,
             prior_check: bool = True, log: Callable[[str], None] = lambda s: None) -> dict[str, Any]:
    split = temporal_split(ds, cutoff=cutoff, horizon=horizon, max_team=max_team, min_pre_works=min_pre_works)
    queries = list(split.queries)
    if max_queries and len(queries) > max_queries:
        queries = sorted(random.Random(seed).sample(queries, max_queries))
    pos = split.positives
    clusters = cluster_labels(queries, [(q, p) for q in queries for p in pos[q]])
    cands = {q: [c for c in split.candidates if c != q and c not in split.prior.get(q, set())] for q in queries}
    result: dict[str, Any] = {
        "schema": 1, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset": {**ds.meta, "synthetic": ds.synthetic},
        "split": {"cutoff_year": cutoff, "horizon_years": horizon, "max_team_for_positives": max_team,
                  "min_pre_cutoff_works": min_pre_works, **split.stats, "n_queries_scored": len(queries)},
        "pool": {"candidates_per_query": _dist([len(cands[q]) for q in queries]),
                 "positives_per_query": _dist([len(pos[q]) for q in queries]),
                 "prior_coauthors_excluded_per_query": _dist([len(split.prior.get(q, set())) for q in queries])},
        "bootstrap": {"reps": reps, "seed": seed, "n_queries": len(queries), "n_clusters": len(set(clusters)),
                      "interval": "95% percentile, cluster bootstrap (queries linked by positive pairs resampled "
                                  "together); lo_query/hi_query in result.json are the naive per-query interval, "
                                  "comparison only"},
        "systems": {}, "deltas": {}, "prior_check": {}, "limits": LIMITS,
    }
    if not queries:
        result["note"] = "no query has a first-time co-author in the window: nothing to score"
        return result
    per_query: dict[str, dict[str, list[float]]] = {}
    for s in systems:
        entry: dict[str, Any] = {"kind": s.kind, "model": s.model, "dim": s.dim, "available": not s.unavailable}
        result["systems"][s.name] = entry
        if s.unavailable:
            entry["unavailable_reason"] = s.unavailable
            continue
        if s.kind == "baseline":
            vals = baseline_per_query(split, queries, cands, pos, seed, same_field=(s.name == "random-same-field"))
            lists = [_random_lists(split, queries, cands, seed, rep, s.name == "random-same-field").__getitem__
                     for rep in range(RANDOM_REPEATS)]
        else:
            assert s.embedder is not None
            log(f"{s.name}: fingerprinting {len(split.candidates)} candidates, ranking {len(queries)} queries")
            try:
                run = run_production(split, s.embedder, queries)
            except Exception as exc:  # noqa: BLE001 - a model that cannot load is reported, not fatal
                entry.update(available=False, unavailable_reason=f"{type(exc).__name__}: {str(exc)[:300]}")
                continue
            vals = production_per_query(run, pos, queries)
            lists = [{q: run.top[q][10] for q in queries}.__getitem__]
            mismatched = [q for q in queries if len(run.full[q]) != run.n_candidates[q]]
            agree = [run.full[q][:10] == run.top[q][10] for q in queries]
            entry["diagnostics"] = {
                "fingerprints": run.n_fingerprints, "embedding_cache_misses": run.cache_misses,
                "random_pair_cosine": run.unrelated_cosine,
                "similarity_floor_used": (ranking.SIM_FLOOR if ranking.SIM_FLOOR is not None
                                          else float(getattr(s.embedder, "similarity_floor", 0.0) or 0.0)),
                "seconds_embedding": round(run.seconds_embedding, 2), "seconds_ranking": round(run.seconds_ranking, 2),
                "queries_where_full_list_length_differs_from_candidate_count": len(mismatched),
                "share_top10_equal_to_full_rerank_top10": round(sum(agree) / len(agree), 4),
                "full_rerank_recall@10": summarize(
                    {"recall@10": [recall_at(run.full[q], pos[q], 10) for q in queries]}, reps, seed, clusters)["recall@10"],
            }
            if prior_check:
                result["prior_check"][s.name] = _prior_check(split, s.embedder, reps, seed, max_queries)
        per_query[s.name] = vals
        entry["metrics"] = summarize(vals, reps, seed, clusters)
        entry.update(_breakdowns(split, queries, vals, lists, pos, reps, seed, clusters))
    names = list(per_query)
    for a in names:
        if result["systems"][a]["kind"] != "production":
            continue
        for b in names:
            if a != b:
                result["deltas"][f"{a} - {b}"] = {m: paired_bootstrap(per_query[a][m], per_query[b][m], reps, seed,
                                                                         clusters=clusters)
                                                  for m in METRICS}
    return result


def _prior_check(split: Split, embedder: Embedder, reps: int, seed: int, max_queries: int | None) -> dict[str, Any]:
    """Cold network: nobody is connected yet. How do known collaborators rank, and how do new co-authors fare when
    known collaborators compete for the same slots?"""
    known = {q: split.prior.get(q, set()) for q in split.candidates if split.prior.get(q)
             and len(split.pre_works[q]) >= split.min_pre_works}
    queries = sorted(set(known) | set(split.queries))
    if max_queries and len(queries) > max_queries:
        queries = sorted(random.Random(seed + 1).sample(queries, max_queries))
    run = run_production(split, embedder, queries, prior_connected=False)
    kq = [q for q in queries if q in known]
    nq = [q for q in queries if q in split.positives]
    edges = [(q, p) for q in kq for p in known[q]] + [(q, p) for q in nq for p in split.positives[q]]
    lab = dict(zip(queries, cluster_labels(queries, edges), strict=True))
    return {"n_queries_prior": len(kq), "n_queries_new": len(nq),
            "prior_coauthors": summarize(production_per_query(run, known, kq), reps, seed, [lab[q] for q in kq])
            if kq else {},
            "new_coauthors_cold_network": summarize(production_per_query(run, split.positives, nq), reps, seed,
                                                    [lab[q] for q in nq]) if nq else {}}
