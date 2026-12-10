"""L8: cluster bootstrap as the headline interval."""
from __future__ import annotations

import json

import pytest

from agora.core.embeddings import HashingEmbedder
from agora.modules.matching.evaluation.evaluate import System, evaluate
from agora.modules.matching.evaluation.metrics import (
    bootstrap_ci,
    cluster_bootstrap_ci,
    cluster_labels,
    paired_bootstrap,
    summarize,
)
from agora.modules.matching.evaluation.report import render_markdown
from agora.modules.matching.evaluation.synthetic import build_synthetic


def test_cluster_labels_are_connected_components():
    q = ["a", "b", "c", "d", "e"]
    labels = cluster_labels(q, [("a", "b"), ("b", "x"), ("c", "x"), ("d", "e")])
    assert labels[0] == labels[1] == labels[2] and labels[3] == labels[4] and labels[0] != labels[3]
    assert cluster_labels(["a", "b"], []) == [0, 1]  # no edges: every query is its own cluster


def test_duplicated_pairs_do_not_shrink_the_interval():
    # 10 independent pairs, each counted from both sides (value duplicated): the naive interval pretends n = 20.
    base = [0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 0.0]
    values = [v for v in base for _ in (0, 1)]
    clusters = [i // 2 for i in range(20)]
    naive = bootstrap_ci(values, reps=2000, seed=1)
    cl = cluster_bootstrap_ci(values, clusters, reps=2000, seed=1)
    assert cl["mean"] == pytest.approx(naive["mean"]) and cl["n_clusters"] == 10
    assert (cl["hi"] - cl["lo"]) > 1.2 * (naive["hi"] - naive["lo"])
    assert cl["lo_query"] == pytest.approx(naive["lo"]) and cl["hi_query"] == pytest.approx(naive["hi"])
    # With every query its own cluster the two intervals agree in width (same resampling scheme).
    single = cluster_bootstrap_ci(base, list(range(10)), reps=2000, seed=1)
    nb = bootstrap_ci(base, reps=2000, seed=1)
    assert (single["hi"] - single["lo"]) == pytest.approx(nb["hi"] - nb["lo"], abs=0.08)


def test_cluster_bootstrap_is_deterministic_and_handles_edges():
    v, c = [0.2, 0.8, 0.5, 0.5], [0, 0, 1, 1]
    assert cluster_bootstrap_ci(v, c, reps=100, seed=4) == cluster_bootstrap_ci(v, c, reps=100, seed=4)
    one = cluster_bootstrap_ci(v, [0, 0, 0, 0], reps=50)
    assert one["lo"] == one["hi"] == one["mean"] and one["n_clusters"] == 1
    assert cluster_bootstrap_ci([], [])["n_clusters"] == 0
    with pytest.raises(ValueError):
        cluster_bootstrap_ci([1.0], [0, 1])
    d = paired_bootstrap([1.0, 1.0, 0.0], [0.0, 0.0, 0.0], reps=100, clusters=[0, 0, 1])
    assert d["n_clusters"] == 2 and d["mean"] == pytest.approx(2 / 3)
    assert "n_clusters" in summarize({"m": [1.0, 0.0]}, 10, 0, [0, 1])["m"]
    assert "n_clusters" not in summarize({"m": [1.0, 0.0]}, 10, 0)["m"]


def test_evaluate_reports_cluster_interval_as_headline_and_naive_as_labelled():
    ds = build_synthetic(seed=3, n_fields=3, topics_per_field=2, authors_per_topic=6)
    r = evaluate(ds, [System("random", "baseline", model="-"),
                      System("hashing", "production", HashingEmbedder(256), "hashing-stand-in", 256)],
                 cutoff=2020, reps=200, seed=1)
    b = r["bootstrap"]
    assert "cluster" in b["interval"] and 0 < b["n_clusters"] <= b["n_queries"]
    m = r["systems"]["hashing"]["metrics"]["recall@10"]
    assert m["n_clusters"] == b["n_clusters"] and {"lo_query", "hi_query"} <= set(m)
    assert r["deltas"]["hashing - random"]["mrr"]["n_clusters"] == b["n_clusters"]
    assert r["prior_check"]["hashing"]["prior_coauthors"]["recall@10"]["n_clusters"] >= 1
    json.dumps(r, default=str)
    md = render_markdown(r)
    assert "cluster-bootstrap" in md and "Naive per-query interval" in md and "excluded for an incomplete" in md


def test_known_collaborator_lines_flag_degenerate_cluster_intervals():
    """Regression (real compbio slice, 2026-12-10): in the cold-network run prior co-author edges join almost every
    query into one component; the report printed 'recall@10 0.101 [0.101, 0.101]' (1 cluster) as if it were exact."""
    ds = build_synthetic(seed=3, n_fields=3, topics_per_field=2, authors_per_topic=6)
    r = evaluate(ds, [System("hashing", "production", HashingEmbedder(256), "hashing-stand-in", 256)],
                 cutoff=2020, reps=50, seed=1)
    pc = r["prior_check"]["hashing"]
    for part in ("prior_coauthors", "new_coauthors_cold_network"):
        for m in pc[part].values():
            m["n_clusters"] = 1
    md = render_markdown(r)
    line = next(x for x in md.splitlines() if x.startswith("- hashing: prior co-authors"))
    assert "1 cluster" in line and "unreliable" in line and "naive per-query" in line
