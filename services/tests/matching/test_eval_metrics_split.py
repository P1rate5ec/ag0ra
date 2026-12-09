"""Evaluation harness: metrics and the leakage-safe temporal split (pure functions, no database)."""
from __future__ import annotations

import math

import pytest

from agora.modules.matching.evaluation.dataset import (
    dataset_from_dict,
    integrations_order,
    primary_field,
    temporal_split,
)
from agora.modules.matching.evaluation.metrics import (
    bootstrap_ci,
    ndcg_at,
    paired_bootstrap,
    recall_at,
    reciprocal_rank,
)


def test_metrics_hand_computed():
    ranked = ["a", "b", "c", "d"]
    assert recall_at(ranked, {"b", "z"}, 2) == 0.5
    assert recall_at(ranked, set(), 2) == 0.0
    assert reciprocal_rank(ranked, {"c", "d"}) == pytest.approx(1 / 3)
    assert reciprocal_rank(ranked, {"z"}) == 0.0
    # hit at rank 2, one positive: DCG = 1/log2(3), ideal = 1
    assert ndcg_at(ranked, {"b"}, 10) == pytest.approx(1 / math.log2(3))
    assert ndcg_at(["x", "y"], {"x", "y"}, 10) == pytest.approx(1.0)


def test_bootstrap_is_deterministic_and_brackets_the_mean():
    vals = [0.0, 1.0, 0.5, 0.25, 0.75, 1.0, 0.0, 0.5]
    a, b = bootstrap_ci(vals, reps=500, seed=3), bootstrap_ci(vals, reps=500, seed=3)
    assert a == b
    assert a["lo"] <= a["mean"] <= a["hi"] and a["n"] == len(vals)
    assert bootstrap_ci([0.4] * 5, reps=50)["lo"] == pytest.approx(0.4)
    d = paired_bootstrap([1.0, 1.0, 1.0], [0.0, 0.5, 1.0], reps=200)
    assert d["mean"] == pytest.approx(0.5)
    with pytest.raises(ValueError):
        paired_bootstrap([1.0], [1.0, 2.0])
    assert math.isnan(bootstrap_ci([])["mean"])


def _w(wid, year, keys, field="Bio", title="t"):
    return {"id": wid, "year": year, "title": title, "abstract": "", "topics": [{"name": "x", "field": field}],
            "coauthor_keys": keys}


def _ds(authors):
    return dataset_from_dict({"meta": {}, "authors": authors})


def test_split_excludes_prior_coauthors_and_uses_orcid_keys():
    # A and B co-wrote before the cut-off (B keyed by ORCID), then again after: B is prior, never a positive.
    # A and C first co-write after the cut-off: C is a positive. D only appears after the window: a negative.
    ds = _ds([
        {"id": "A", "keys": [], "works": [_w("W1", 2018, ["A", "0000-B"]), _w("W2", 2019, ["A"]),
                                          _w("W3", 2021, ["A", "0000-B"]), _w("W4", 2021, ["A", "C"]),
                                          _w("W5", 2024, ["A", "D"])]},
        {"id": "B", "keys": ["0000-B"], "works": [_w("W1", 2018, ["A", "0000-B"])]},
        {"id": "C", "keys": [], "works": [_w("W6", 2017, ["C"]), _w("W4", 2021, ["A", "C"])]},
        {"id": "D", "keys": [], "works": [_w("W7", 2016, ["D"])]},
    ])
    sp = temporal_split(ds, cutoff=2020, horizon=2)
    assert sp.positives["A"] == {"C"}
    assert "B" in sp.prior["A"] and "A" in sp.prior["B"]
    assert sp.queries == ["A"]  # C has a positive (A) but only one pre-cut-off work (< min_pre_works=2)
    assert "D" in sp.candidates and "D" not in sp.positives["A"]  # co-wrote after the window: a negative
    assert [w["id"] for w in sp.pre_works["A"]] == ["W2", "W1"]
    # No post-cut-off work ever reaches the fingerprint input.
    assert all(w["year"] < 2020 for ws in sp.pre_works.values() for w in ws)


def test_split_min_pre_works_and_unreachable_positive():
    ds = _ds([
        {"id": "A", "keys": [], "works": [_w("W1", 2018, ["A"]), _w("W2", 2019, ["A"]), _w("W3", 2020, ["A", "N"])]},
        {"id": "N", "keys": [], "works": [_w("W3", 2020, ["A", "N"])]},  # newcomer: no pre-cut-off work
        {"id": "C", "keys": [], "works": [_w("W4", 2019, ["C"]), _w("W5", 2020, ["C", "A"])]},
    ])
    sp = temporal_split(ds, cutoff=2020, horizon=2, min_pre_works=2)
    assert "N" not in sp.candidates
    assert sp.positives["A"] == {"C"}
    assert sp.stats["n_unreachable_positives"] >= 1
    assert "C" not in sp.queries  # only one pre-cut-off work


def test_split_shared_work_id_counts_as_prior_even_with_truncated_author_list():
    # OpenAlex truncates very long author lists: the shared work id still proves they already worked together.
    ds = _ds([
        {"id": "A", "keys": [], "works": [_w("W1", 2018, ["A"]), _w("W0", 2017, ["A"]), _w("W9", 2021, ["A", "B"])]},
        {"id": "B", "keys": [], "works": [_w("W1", 2018, ["B"]), _w("W8", 2016, ["B"])]},
    ])
    sp = temporal_split(ds, cutoff=2020)
    assert sp.positives == {} and sp.queries == []
    assert "B" in sp.prior["A"]
    assert sp.stats["n_prior_pairs_found_only_by_shared_work_id"] == 1


def test_split_skips_large_team_and_undated_works():
    big = ["A", "B"] + [f"X{i}" for i in range(30)]
    ds = _ds([
        {"id": "A", "keys": [], "works": [_w("W1", 2018, ["A"]), _w("W2", 2019, ["A"]), _w("W3", 2021, big),
                                          {**_w("W4", None, ["A", "B"])}]},
        {"id": "B", "keys": [], "works": [_w("W5", 2018, ["B"]), _w("W3", 2021, big)]},
    ])
    sp = temporal_split(ds, cutoff=2020, max_team=25)
    assert sp.queries == []
    assert sp.stats["n_large_team_future_works_skipped"] == 2
    assert sp.stats["n_undated_works_dropped"] == 1


def test_integrations_order_and_primary_field():
    ws = [_w("a", 2018, [], title="b"), _w("b", 2020, [], title="z"), _w("c", None, []), _w("d", 2018, [], title="a")]
    assert [w["id"] for w in integrations_order(ws)] == ["b", "d", "a", "c"]
    assert primary_field([_w("a", 1, [], "Phys"), _w("b", 1, [], "Bio"), _w("c", 1, [], "Bio")]) == "Bio"
    assert primary_field([_w("a", 1, [], "Phys"), _w("b", 1, [], "Bio")]) == "Bio"  # tie: alphabetical
    assert primary_field([]) == ""
