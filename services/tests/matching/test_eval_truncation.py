"""`--check-truncation`: the pure parts with a fake embedder and tokenizer, and the CLI skip message."""
from __future__ import annotations

import math

import pytest

from agora.modules.matching.evaluation import __main__ as cli
from agora.modules.matching.evaluation.synthetic import build_synthetic
from agora.modules.matching.evaluation.truncation import (
    cosine,
    percentile,
    record_fingerprint_texts,
    render_truncation,
    truncation_report,
)


class WordTok:
    max_length = 8

    def encode(self, text):
        return text.split()

    def decode(self, ids):
        return " ".join(ids)


class FirstWordsEmbedder:
    """Vector = counts of 'a' and 'b' words: the tail changes the vector when it holds other words."""
    dim = 2

    def embed(self, texts):
        return [[float(t.split().count("a")), float(t.split().count("b"))] for t in texts]


def test_math_helpers():
    assert percentile([1, 2, 3, 4], 0.5) == 2.5 and math.isnan(percentile([], 0.5))
    assert cosine([1, 0], [1, 0]) == 1 and cosine([1, 0], [0, 1]) == 0 and math.isnan(cosine([0, 0], [1, 0]))


def test_report_counts_tokens_and_compares_full_with_cut():
    short = "a a a"
    same_tail = " ".join(["a"] * 12)  # cut at 5 tokens keeps direction: cosine 1
    diff_tail = " ".join(["a"] * 5 + ["b"] * 7)  # the tail flips the direction
    r = truncation_report([short, same_tail, diff_tail, ""], FirstWordsEmbedder(), WordTok(), cut=5)
    assert r["n_texts"] == 3 and r["tokens"]["max"] == 12 and r["tokens"]["median"] == 12
    assert r["share_over_cut"] == pytest.approx(2 / 3, abs=1e-3)
    assert r["share_over_model_max"] == pytest.approx(2 / 3, abs=1e-3)
    assert r["n_compared"] == 2
    cos = r["cosine_full_vs_cut"]
    assert cos["min"] == pytest.approx(5 / math.hypot(5, 7)) and cos["median"] == pytest.approx(
        (1.0 + 5 / math.hypot(5, 7)) / 2)
    text = render_truncation(r)
    assert "median" in text and "p95" in text and "cosine" in text


def test_nothing_over_the_cut_and_empty_input():
    r = truncation_report(["a b"], FirstWordsEmbedder(), WordTok(), cut=5)
    assert r["cosine_full_vs_cut"] is None and r["share_over_cut"] == 0
    assert "none over the cut" in render_truncation(r)
    assert truncation_report([], FirstWordsEmbedder(), WordTok()) == {"n_texts": 0}
    assert "no fingerprint text" in render_truncation({"n_texts": 0})


def test_record_fingerprint_texts_uses_production_text_without_post_cutoff_works():
    from agora.modules.matching.evaluation.dataset import temporal_split
    from agora.modules.matching.evaluation.synthetic import LEAK_TOKEN

    sp = temporal_split(build_synthetic(seed=3, n_fields=2, topics_per_field=2, authors_per_topic=4), cutoff=2020)
    texts = record_fingerprint_texts(sp, sample=5, seed=1)
    assert 0 < len(texts) <= 5 and not any(LEAK_TOKEN in t for t in texts)


def test_cli_skips_clearly_without_a_model(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AGORA_EMBEDDING_MODEL", raising=False)
    code = cli.main(["evaluate", "--synthetic", "--check-truncation", "--out", str(tmp_path)])
    assert code == 0 and "truncation check skipped" in capsys.readouterr().err
    assert not (tmp_path / "result.json").exists()  # diagnostic only, no scoring


def test_long_side_can_be_capped_and_compare_sample_limited():
    """Full-length nomic texts (~8k tokens) need >10 GB each on CPU; the check can compare the first `full_cap`
    tokens with the first `cut` instead, on at most `max_compare` texts, and says so in the report."""
    diff_tail = " ".join(["a"] * 5 + ["b"] * 7)
    r = truncation_report([diff_tail, diff_tail + " c", "a a"], FirstWordsEmbedder(), WordTok(), cut=5,
                          full_cap=8, max_compare=1)
    assert r["full_side_tokens"] == 8 and r["n_compared"] == 1 and r["tokens"]["max"] == 13
    assert r["cosine_full_vs_cut"]["min"] == pytest.approx(5 / math.hypot(5, 3))
    assert "first 8 tokens" in render_truncation(r)


def test_share_over_cut_counts_every_text_not_only_the_compared_sample():
    """Regression (test server, 2026-12-10): with `max_compare=40` the report said 40% of 100 texts were over 512
    tokens while the median was ~7,600 tokens; the share was taken from the capped comparison list."""
    long = " ".join(["a"] * 9)
    r = truncation_report([long] * 4 + ["a"], FirstWordsEmbedder(), WordTok(), cut=5, max_compare=1)
    assert r["n_compared"] == 1
    assert r["share_over_cut"] == pytest.approx(4 / 5)
