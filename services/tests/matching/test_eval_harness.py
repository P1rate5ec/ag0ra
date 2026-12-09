"""Evaluation harness end to end on the synthetic fixture. These tests check the HARNESS (real code path, no
leakage, isolation, reporting); the synthetic numbers say nothing about match quality."""
from __future__ import annotations

import json

import pytest

from agora.core import embeddings
from agora.core.embeddings import HashingEmbedder
from agora.modules.matching import deps, fingerprint, service
from agora.modules.matching.evaluation import __main__ as cli
from agora.modules.matching.evaluation.dataset import dataset_to_dict, temporal_split
from agora.modules.matching.evaluation.evaluate import System, evaluate
from agora.modules.matching.evaluation.harness import run_production
from agora.modules.matching.evaluation.report import NO_MODEL, SYNTHETIC_BANNER, render_markdown
from agora.modules.matching.evaluation.synthetic import LEAK_TOKEN, build_synthetic


@pytest.fixture
def small():
    return build_synthetic(seed=3, n_fields=3, topics_per_field=2, authors_per_topic=6)


def test_synthetic_fixture_is_deterministic():
    a = json.dumps(dataset_to_dict(build_synthetic(seed=11)), sort_keys=True)
    b = json.dumps(dataset_to_dict(build_synthetic(seed=11)), sort_keys=True)
    c = json.dumps(dataset_to_dict(build_synthetic(seed=12)), sort_keys=True)
    assert a == b and a != c
    assert build_synthetic().synthetic is True


def test_production_path_is_what_gets_scored(small, monkeypatch):
    calls = {"suggestions": 0, "refresh": 0}
    real_sugg, real_refresh = service.suggestions, fingerprint.refresh

    def spy_sugg(db, uid, limit=10):
        calls["suggestions"] += 1
        return real_sugg(db, uid, limit=limit)

    def spy_refresh(db, uid):
        calls["refresh"] += 1
        return real_refresh(db, uid)

    monkeypatch.setattr(service, "suggestions", spy_sugg)
    monkeypatch.setattr(fingerprint, "refresh", spy_refresh)
    sp = temporal_split(small, cutoff=2020)
    run = run_production(sp, HashingEmbedder(256), sp.queries[:4])
    assert calls["suggestions"] == 4 * 3  # limit=10, limit=20, limit=<all> per query
    assert calls["refresh"] == 2 * len(sp.candidates)  # recording pass + real pass
    assert run.n_fingerprints == len(sp.candidates)
    for q in sp.queries[:4]:
        assert len(run.top[q][10]) == 10
        assert run.top[q][10] == run.full[q][:10]
        assert len(run.full[q]) == run.n_candidates[q]


def test_no_post_cutoff_text_reaches_a_fingerprint(small):
    assert any(LEAK_TOKEN in (w.get("abstract") or "") for a in small.authors for w in a.works)
    sp = temporal_split(small, cutoff=2020)
    run = run_production(sp, HashingEmbedder(256), sp.queries[:2])
    assert run.embedded_texts and not any(LEAK_TOKEN in t for t in run.embedded_texts)


def test_prior_coauthors_are_filtered_by_production_when_connected(small):
    sp = temporal_split(small, cutoff=2020)
    qs = [q for q in sp.queries if sp.prior.get(q)][:5]
    assert qs
    on = run_production(sp, HashingEmbedder(256), qs, prior_connected=True)
    off = run_production(sp, HashingEmbedder(256), qs, prior_connected=False)
    for q in qs:
        assert not set(on.full[q]) & sp.prior[q]
        assert sp.prior[q] <= set(off.full[q])
        assert q not in on.full[q]


def test_harness_restores_deps_and_embedder(small):
    before = {n: getattr(deps, n) for n in ("works_for", "connected_or_pending", "visible_profile")}
    emb = embeddings.get_embedder()
    sp = temporal_split(small, cutoff=2020)
    run_production(sp, HashingEmbedder(256), sp.queries[:1])
    assert {n: getattr(deps, n) for n in before} == before
    assert embeddings.get_embedder() is emb


def _systems():
    return [System("random", "baseline", model="-"), System("random-same-field", "baseline", model="-"),
            System("hashing", "production", HashingEmbedder(256), "hashing-stand-in", 256),
            System("model", "production", model="-", unavailable="no model: test")]


def test_evaluate_end_to_end_on_synthetic(small):
    r = evaluate(small, _systems(), cutoff=2020, reps=100, seed=1)
    sysd = r["systems"]
    assert r["dataset"]["synthetic"] is True
    assert sysd["model"]["available"] is False and "metrics" not in sysd["model"]
    n = r["pool"]["candidates_per_query"]["max"]
    assert n == len(small.authors) - 2  # everyone but self and the one lab-mate (prior co-author)
    # Harness sanity: random recall@10 is close to 10 / pool; a word-overlap ranker beats it on made-up topics.
    assert abs(sysd["random"]["metrics"]["recall@10"]["mean"] - 10 / n) < 0.08
    assert sysd["hashing"]["metrics"]["recall@10"]["mean"] > sysd["random"]["metrics"]["recall@10"]["mean"]
    assert r["deltas"]["hashing - random"]["recall@10"]["lo"] > 0
    assert set(sysd["hashing"]["per_field"]) == {"Synthetic Field 0", "Synthetic Field 1", "Synthetic Field 2"}
    assert sysd["hashing"]["diagnostics"]["queries_where_full_list_length_differs_from_candidate_count"] == 0
    assert r["prior_check"]["hashing"]["prior_coauthors"]["recall@10"]["n"] > 0
    for m in ("recall@10", "recall@20", "mrr", "ndcg@10"):
        s = sysd["hashing"]["metrics"][m]
        assert s["lo"] <= s["mean"] <= s["hi"]
    md = render_markdown(r)
    assert SYNTHETIC_BANNER in md and NO_MODEL in md
    assert "Candidate pool per query" in md and "NOT RUN: no model: test" in md


def test_unloadable_model_is_reported_not_fatal(small):
    class Broken:
        dim = 256

        def embed(self, texts):
            raise OSError("download blocked")

    r = evaluate(small, [System("model", "production", Broken(), "some/model", 256)], cutoff=2020, reps=10,
                 prior_check=False)
    assert r["systems"]["model"]["available"] is False
    assert "OSError: download blocked" in r["systems"]["model"]["unavailable_reason"]
    assert NO_MODEL in render_markdown(r)


def test_cli_writes_json_and_markdown(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AGORA_EMBEDDING_MODEL", raising=False)
    code = cli.main(["evaluate", "--synthetic", "--seed", "5", "--bootstrap", "50", "--no-prior-check",
                     "--max-queries", "20", "--out", str(tmp_path)])
    assert code == 0
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["split"]["n_queries_scored"] == 20
    assert result["systems"]["model"]["available"] is False
    assert SYNTHETIC_BANNER in (tmp_path / "report.md").read_text()
    out = tmp_path / "fixture.json"
    assert cli.main(["synthetic", "--seed", "5", "--out", str(out)]) == 0
    assert json.loads(out.read_text())["meta"]["synthetic"] is True
