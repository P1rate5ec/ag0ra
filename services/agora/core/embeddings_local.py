"""Self-hosted text embeddings with fastembed (ONNX on CPU). Nothing is sent to an outside service.

The model is downloaded once (from Hugging Face) into `cache_dir` and then runs offline. For a Matryoshka model such
as nomic-embed-text-v1.5 the first `dim` components are kept and re-normalised, so the database's vector(dim)
columns do not change. Models that need a task prefix get it here, so callers pass plain text.

Long texts are cut into `chunk_tokens`-token pieces, each embedded, and the piece vectors averaged and
re-normalised. A member's fingerprint text (profile plus up to 30 abstracts) has a median of 6,000 to 7,600 tokens
on real OpenAlex slices; one full 8,192-token pass was OOM-killed at 10 GB on the test server (attention memory
grows with length squared), and 512-token chunk-averaging scored clearly better than keeping only the first 512
tokens (docs/matching-evaluation.md). Chunking bounds memory per call and lets every work count.
"""
from __future__ import annotations

import math
from typing import Any

# Prefix the model expects for stored documents and queries alike (Agora compares profiles with profiles,
# so one symmetric prefix is used).
_PREFIXES = {
    "nomic-ai/nomic-embed-text-v1.5": "clustering: ",
    "nomic-ai/nomic-embed-text-v1.5-Q": "clustering: ",
}


# Cosine of two unrelated texts for each model (matching calibrates similarity against it: matching/ranking.py).
# Measured on real OpenAlex fingerprint texts (docs/matching-evaluation.md); models not listed use 0.
SIMILARITY_FLOORS: dict[str, float] = {}

# Fallback piece size in characters when the model's tokenizer cannot be read (about 512 tokens of English prose).
_FALLBACK_CHUNK_CHARS = 2000


class _Chunker:
    """Splits text into pieces of at most `size` tokens with a COPY of the model's tokenizer (truncation and padding
    off); falls back to whitespace-aligned character pieces when no tokenizer is available."""

    def __init__(self, tok: Any, size: int) -> None:
        self.size = size
        self._tok: Any = None
        try:
            from tokenizers import Tokenizer

            copy = Tokenizer.from_str(tok.to_str())
            copy.no_truncation()
            copy.no_padding()
            self._tok = copy
        except Exception:  # noqa: BLE001 - no tokenizer: character fallback below
            self._tok = None

    def split(self, text: str) -> list[str]:
        if self._tok is not None:
            ids = self._tok.encode(text, add_special_tokens=False).ids
            if len(ids) <= self.size:
                return [text]
            return [str(self._tok.decode(ids[i:i + self.size])) for i in range(0, len(ids), self.size)]
        return _char_pieces(text, _FALLBACK_CHUNK_CHARS)


def _char_pieces(text: str, size: int) -> list[str]:
    if len(text) <= size:
        return [text]
    pieces, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            space = text.rfind(" ", start + size // 2, end)
            end = space if space > start else end
        pieces.append(text[start:end])
        start = end
    return pieces


def _mean_normalised(vectors: list[list[float]]) -> list[float]:
    acc = [sum(col) / len(vectors) for col in zip(*vectors, strict=True)]
    norm = math.sqrt(sum(x * x for x in acc))
    return [x / norm for x in acc] if norm else acc


class FastEmbedEmbedder:
    def __init__(self, model: str, dim: int, cache_dir: str | None = None, batch_size: int = 32,
                 chunk_tokens: int = 512):
        self.model_name = model
        self.dim = dim
        self.cache_dir = cache_dir
        self.batch_size = batch_size
        self.chunk_tokens = chunk_tokens
        self.similarity_floor = SIMILARITY_FLOORS.get(model, 0.0)
        self._model: Any = None
        self._chunker: _Chunker | None = None

    def _load(self) -> Any:
        if self._model is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as exc:  # pragma: no cover - depends on the optional extra
                raise RuntimeError('AGORA_EMBEDDING_MODEL is set but fastembed is missing: '
                                   'pip install ".[embeddings]"') from exc
            self._model = TextEmbedding(self.model_name, cache_dir=self.cache_dir)
        return self._model

    def chunker(self) -> _Chunker:
        if self._chunker is None:
            tok = getattr(getattr(self._load(), "model", None), "tokenizer", None)
            self._chunker = _Chunker(tok, self.chunk_tokens)
        return self._chunker

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        chunker = self.chunker()
        pieces = [chunker.split(t or "") for t in texts]
        flat = self._embed_pieces([p for ps in pieces for p in ps])
        out: list[list[float]] = []
        i = 0
        for ps in pieces:
            group = flat[i:i + len(ps)]
            i += len(ps)
            out.append(group[0] if len(group) == 1 else _mean_normalised(group))
        return out

    def _embed_pieces(self, texts: list[str]) -> list[list[float]]:
        prefix = _PREFIXES.get(self.model_name, "")
        raw = self._load().embed([prefix + t for t in texts], batch_size=self.batch_size)
        out: list[list[float]] = []
        for vec in raw:
            values = [float(x) for x in list(vec)]
            if len(values) < self.dim:
                raise ValueError(f"{self.model_name} gives {len(values)} dimensions; AGORA_EMBEDDING_DIM is {self.dim}")
            cut = values[: self.dim]
            norm = math.sqrt(sum(x * x for x in cut))
            out.append([x / norm for x in cut] if norm else cut)
        return out
