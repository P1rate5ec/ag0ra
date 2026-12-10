"""Embedder variants (capped / chunk-and-average) used where the full-length model does not fit in memory."""
from __future__ import annotations

import math

from agora.modules.matching.evaluation import __main__ as cli
from agora.modules.matching.evaluation.variants import ChunkAverageEmbedder, TokenCappedEmbedder


class WordTok:
    max_length = 8192

    def encode(self, text: str) -> list[int]:
        return [len(w) for w in text.split()]

    def decode(self, ids: list[int]) -> str:
        return " ".join("x" * i for i in ids)


class LenEmbedder:
    dim = 2

    def __init__(self) -> None:
        self.seen: list[str] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.seen += texts
        return [[float(len(t.split())), 1.0] for t in texts]


def test_capped_embedder_sends_only_the_first_tokens():
    inner = LenEmbedder()
    out = TokenCappedEmbedder(inner, WordTok(), max_tokens=3).embed(["a b c d e", "a b"])
    assert out == [[3.0, 1.0], [2.0, 1.0]]
    assert all(len(t.split()) <= 3 for t in inner.seen)


def test_chunk_average_covers_the_whole_text_and_is_normalised():
    inner = LenEmbedder()
    emb = ChunkAverageEmbedder(inner, WordTok(), chunk=2)
    assert len(emb.chunks("a bb ccc dddd eeeee")) == 3
    v = emb.embed(["a bb ccc dddd eeeee"])[0]
    assert sum(len(t.split()) for t in inner.seen) == 5  # every token reaches the model once
    assert math.isclose(math.hypot(*v), 1.0)
    mean = [(2 + 2 + 1) / 3, 1.0]
    n = math.hypot(*mean)
    assert math.isclose(v[0], mean[0] / n) and math.isclose(v[1], mean[1] / n)


def test_cli_rejects_unknown_variant():
    try:
        cli._systems(["model-bogus"], "")
    except SystemExit as exc:
        assert "unknown system" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected SystemExit")
