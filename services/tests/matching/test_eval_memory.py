"""Memory-bounded embedding in the harness. Found on the test server (2026-12-10): nomic-embed-text-v1.5 accepts
8192 tokens, fingerprint texts reach that length, and fastembed pads a batch to its longest text, so batches of 32
long texts asked for >20 GB and the kernel OOM-killed the run. The harness must embed long texts in small batches
and never embed the same text twice across runs."""
from __future__ import annotations

from agora.core.embeddings import HashingEmbedder
from agora.modules.matching.evaluation.dataset import temporal_split
from agora.modules.matching.evaluation.harness import (
    MemoEmbedder,
    _batch_embed,
    est_tokens,
    run_production,
    token_batches,
)
from agora.modules.matching.evaluation.synthetic import build_synthetic
from agora.modules.matching.evaluation.truncation import truncation_report


class SpyEmbedder:
    def __init__(self, dim: int = 4) -> None:
        self.dim = dim
        self.batches: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.batches.append(list(texts))
        return [[float(len(t)), 1.0, 0.0, 0.0] for t in texts]


def test_long_texts_go_alone_and_short_ones_together():
    long = "w" * 40_000  # ~10k+ estimated tokens
    short = ["s" * 100 for _ in range(10)]
    batches = token_batches([long, *short, long + "x"], budget=8192 ** 2, max_batch=32)
    assert sorted(len(b) for b in batches) == [1, 1, 10]
    for b in batches:  # padded cost (batch size x longest^2) stays within the budget, or the text is alone
        assert len(b) == 1 or len(b) * max(est_tokens(t) for t in b) ** 2 <= 8192 ** 2


def test_batch_embed_respects_the_budget_and_keeps_every_text():
    spy = SpyEmbedder()
    texts = ["a" * 30_000, "b" * 30_000, *("c" * i for i in range(1, 50))]
    out = _batch_embed(spy, texts)
    assert set(out) == set(texts)
    assert all(len(b) == 1 for b in spy.batches if any(len(t) >= 30_000 for t in b))
    assert out["a" * 30_000][0] == 30_000.0


def test_memo_embedder_embeds_each_text_once_across_runs():
    small = build_synthetic(seed=3, n_fields=2, topics_per_field=2, authors_per_topic=5)
    sp = temporal_split(small, cutoff=2020)
    inner = SpyEmbedder(256)
    inner.embed = lambda texts, _h=HashingEmbedder(256), _s=inner: (_s.batches.append(list(texts)), _h.embed(texts))[1]
    memo = MemoEmbedder(inner)
    run_production(sp, memo, sp.queries[:2])
    first = sum(len(b) for b in inner.batches)
    run_production(sp, memo, sp.queries[:2], prior_connected=False)
    assert first > 0 and sum(len(b) for b in inner.batches) == first


class WordTok:
    max_length = 8192

    def encode(self, text: str) -> list[int]:
        return [len(w) for w in text.split()]

    def decode(self, ids: list[int]) -> str:
        return " ".join("x" * i for i in ids)


def test_truncation_report_embeds_long_texts_one_at_a_time():
    spy = SpyEmbedder()
    texts = [" ".join(["word"] * 9000), " ".join(["word"] * 9001)]
    r = truncation_report(texts, spy, WordTok(), cut=512)
    assert r["n_compared"] == 2
    assert all(len(b) == 1 for b in spy.batches if any(len(t) > 20_000 for t in b))


def test_batch_embed_reports_progress_when_asked(monkeypatch):
    """Multi-hour CPU runs on the test server gave no sign of progress (2026-12-10); `_batch_embed` reports
    'embedded i/n texts' through `harness.PROGRESS` (set by the CLI), at most every `PROGRESS_EVERY_S` seconds."""
    from agora.modules.matching.evaluation import harness

    seen: list[str] = []
    monkeypatch.setattr(harness, "PROGRESS", seen.append)
    monkeypatch.setattr(harness, "PROGRESS_EVERY_S", 0.0)
    _batch_embed(SpyEmbedder(), ["w" * 40_000, "v" * 40_000, "s"])
    assert seen and seen[-1].startswith("embedded 3/3 texts")
    monkeypatch.setattr(harness, "PROGRESS", None)
    _batch_embed(SpyEmbedder(), ["x"])  # silent by default
