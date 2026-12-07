"""Self-hosted embedder: selection by setting, prefixing, truncation to the column size, normalisation.

fastembed and the model download are replaced by a stand-in; no network.
"""
from __future__ import annotations

import math
import sys
import types
from typing import ClassVar

from agora.core import embeddings
from agora.core.config import get_settings
from agora.core.embeddings_local import FastEmbedEmbedder


class _StubTextEmbedding:
    seen: ClassVar[list[str]] = []

    def __init__(self, model_name, cache_dir=None):
        self.model_name = model_name

    def embed(self, texts, batch_size=32):
        _StubTextEmbedding.seen.extend(texts)
        for i, _ in enumerate(texts):
            yield [float(i + 1)] * 768


def _install_stub(monkeypatch):
    mod = types.ModuleType("fastembed")
    mod.TextEmbedding = _StubTextEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", mod)
    _StubTextEmbedding.seen = []


def test_truncates_and_normalises(monkeypatch):
    _install_stub(monkeypatch)
    emb = FastEmbedEmbedder("nomic-ai/nomic-embed-text-v1.5", 256)
    vecs = emb.embed(["protein folding", "graph theory"])
    assert [len(v) for v in vecs] == [256, 256]
    assert all(math.isclose(sum(x * x for x in v), 1.0, rel_tol=1e-9) for v in vecs)
    assert _StubTextEmbedding.seen == ["clustering: protein folding", "clustering: graph theory"]


def test_too_small_model_is_refused(monkeypatch):
    _install_stub(monkeypatch)
    emb = FastEmbedEmbedder("some/model", 1024)
    try:
        emb.embed(["x"])
    except ValueError as exc:
        assert "1024" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_setting_selects_local_model(monkeypatch):
    _install_stub(monkeypatch)
    monkeypatch.setattr(get_settings(), "embedding_model", "nomic-ai/nomic-embed-text-v1.5")
    monkeypatch.setattr(embeddings, "_embedder", None)
    try:
        assert isinstance(embeddings.get_embedder(), FastEmbedEmbedder)
        assert len(embeddings.embed_one("single-cell RNA sequencing")) == get_settings().embedding_dim
    finally:
        embeddings.set_embedder(None)  # type: ignore[arg-type]


def test_default_is_hashing():
    embeddings.set_embedder(None)  # type: ignore[arg-type]
    assert isinstance(embeddings.get_embedder(), embeddings.HashingEmbedder)
