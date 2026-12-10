"""Embedder variants for experiments that the real production embedder cannot run within the test server's memory.

Production (`fingerprint.refresh`) embeds one concatenated string per member (profile + up to 30 abstracts) with
`FastEmbedEmbedder`. nomic-embed-text-v1.5 accepts 8192 tokens; measured on the test server (2026-12-10) the median
fingerprint text of a real slice is ~7,600 tokens, and one 4096-token text already peaks at ~3.7 GB RSS and ~10 s
on CPU (attention memory grows with length^2), so the full-length path was not run. These wrappers change ONLY
what text reaches the model; everything else (text assembly, retrieval, ranking) is still the production code:

- `TokenCappedEmbedder`: the first `max_tokens` tokens of each text (what a 512-token model would see).
- `ChunkAverageEmbedder`: the text cut into `chunk`-token pieces, each embedded, the vectors averaged and
  re-normalised (chunk-and-average: every work contributes, with bounded memory).

They are labelled systems in reports (`model-cap512`, `model-chunk512`), never reported as `model`.
"""
from __future__ import annotations

import math

from agora.core.embeddings import Embedder

from .harness import _batch_embed
from .truncation import TokenizerLike


class TokenCappedEmbedder:
    def __init__(self, inner: Embedder, tokenizer: TokenizerLike, max_tokens: int = 512) -> None:
        self.inner, self.tok, self.max_tokens = inner, tokenizer, max_tokens
        self.dim = inner.dim
        self.similarity_floor = getattr(inner, "similarity_floor", 0.0)

    def _cap(self, text: str) -> str:
        ids = self.tok.encode(text)
        return text if len(ids) <= self.max_tokens else self.tok.decode(ids[: self.max_tokens])

    def embed(self, texts: list[str]) -> list[list[float]]:
        capped = [self._cap(t) for t in texts]
        vecs = _batch_embed(self.inner, capped)
        return [vecs[c] for c in capped]


def _mean_normalised(vs: list[list[float]]) -> list[float]:
    acc = [sum(col) / len(vs) for col in zip(*vs, strict=True)]
    norm = math.sqrt(sum(x * x for x in acc))
    return [x / norm for x in acc] if norm else acc


class ChunkAverageEmbedder:
    def __init__(self, inner: Embedder, tokenizer: TokenizerLike, chunk: int = 512) -> None:
        self.inner, self.tok, self.chunk = inner, tokenizer, chunk
        self.dim = inner.dim
        self.similarity_floor = getattr(inner, "similarity_floor", 0.0)

    def chunks(self, text: str) -> list[str]:
        ids = self.tok.encode(text)
        if len(ids) <= self.chunk:
            return [text]
        return [self.tok.decode(ids[i:i + self.chunk]) for i in range(0, len(ids), self.chunk)]

    def embed(self, texts: list[str]) -> list[list[float]]:
        pieces = [self.chunks(t) for t in texts]
        vecs = _batch_embed(self.inner, [p for ps in pieces for p in ps])
        return [_mean_normalised([vecs[p] for p in ps]) for ps in pieces]
