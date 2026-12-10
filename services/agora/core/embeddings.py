"""Text embeddings behind one interface, so the model can change without touching callers.

The default `HashingEmbedder` is deterministic and offline: good for tests and local dev, but it only matches
shared words. Set AGORA_EMBEDDING_MODEL to run a self-hosted model (see `embeddings_local.py`); any other
model is swapped in with `set_embedder`. Changing the model changes every stored vector: re-embed after a switch.
"""
from __future__ import annotations

import hashlib
import itertools
import math
import re
from typing import Protocol

from .config import get_settings

_TOKEN = re.compile(r"[a-z0-9][a-z0-9\-\+]*")
_STOP = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have", "i", "in", "is", "it", "its", "of", "on", "or", "that", "the", "this", "to", "was", "we", "with", "our", "my", "using", "use", "used", "study", "studies", "research", "work", "working"]
)


class Embedder(Protocol):
    dim: int
    # Optional attribute `similarity_floor: float`: the cosine of two unrelated texts (0 when absent).

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1]


class HashingEmbedder:
    """Feature hashing over words and word pairs, L2-normalised. Similar wording gives similar vectors."""

    similarity_floor = 0.0  # unrelated texts share no words: cosine about 0

    def __init__(self, dim: int = 256):
        self.dim = dim

    def _bucket(self, feature: str) -> tuple[int, float]:
        h = int.from_bytes(hashlib.blake2b(feature.encode(), digest_size=8).digest(), "big")
        return h % self.dim, 1.0 if (h >> 63) & 1 else -1.0

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            toks = tokenize(text)
            feats = toks + [f"{a}_{b}" for a, b in itertools.pairwise(toks)]
            for f in feats:
                i, sign = self._bucket(f)
                vec[i] += sign
            norm = math.sqrt(sum(x * x for x in vec))
            out.append([x / norm for x in vec] if norm else vec)
        return out


_embedder: Embedder | None = None


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        settings = get_settings()
        if settings.embedding_model:
            from .embeddings_local import FastEmbedEmbedder

            _embedder = FastEmbedEmbedder(settings.embedding_model, settings.embedding_dim,
                                          cache_dir=settings.embedding_cache_dir or None)
        else:
            _embedder = HashingEmbedder(settings.embedding_dim)
    return _embedder


def set_embedder(embedder: Embedder) -> None:
    global _embedder
    _embedder = embedder


def embed_one(text: str) -> list[float]:
    return get_embedder().embed([text])[0]
