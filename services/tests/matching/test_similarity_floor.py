"""Similarity is calibrated to the embedder's floor (cosine of unrelated texts) before the fixed bonuses apply.

Regression for the test-server walk 2026-12-10: with the real model, unrelated texts already score ~0.6, so the
cross-field bonus let strangers from another field outrank a same-field near-twin (cosine 0.93)."""
from types import SimpleNamespace

from agora.core import embeddings
from agora.modules.matching import ranking


def _fp(fields, topics=(), methods=()):
    return SimpleNamespace(fields=list(fields), topics=list(topics), methods=list(methods), coauthors=[], needs=[],
                           goals=[], vector=None)


def test_calibrate_maps_floor_to_zero_and_one_to_one():
    assert ranking.calibrate(0.6, 0.6) == 0.0
    assert ranking.calibrate(0.5, 0.6) == 0.0
    assert ranking.calibrate(1.0, 0.6) == 1.0
    assert abs(ranking.calibrate(0.8, 0.6) - 0.5) < 1e-9
    assert ranking.calibrate(0.3, 0.0) == 0.3  # no floor: unchanged (word-overlap stand-in)
    assert ranking.calibrate(-0.2, 0.0) == 0.0


def _scores(monkeypatch, floor):
    monkeypatch.setattr(ranking, "SIM_FLOOR", floor)
    w = dict(ranking.DEFAULT_WEIGHTS)
    me = _fp(["Ecology"], topics=["soil fungi", "drought"], methods=["Bayesian inference"])
    twin = _fp(["Ecology"], topics=["soil fungi", "mycorrhizal networks"], methods=["Bayesian inference"])
    stranger = _fp(["Computer Science"])
    return (ranking.score(ranking.features(me, twin, 0.93), w),
            ranking.score(ranking.features(me, stranger, 0.70), w))


def test_without_calibration_a_cross_field_stranger_beats_the_twin(monkeypatch):
    twin, stranger = _scores(monkeypatch, 0.0)
    assert stranger > twin  # the defect this floor fixes


def test_with_the_model_floor_the_twin_comes_first(monkeypatch):
    twin, stranger = _scores(monkeypatch, 0.6)
    assert twin > stranger


def test_floor_comes_from_the_active_embedder(monkeypatch):
    monkeypatch.setattr(ranking, "SIM_FLOOR", None)
    monkeypatch.setattr(embeddings, "_embedder", SimpleNamespace(dim=8, similarity_floor=0.42))
    assert ranking.sim_floor() == 0.42
    monkeypatch.setattr(embeddings, "_embedder", embeddings.HashingEmbedder(8))
    assert ranking.sim_floor() == 0.0
