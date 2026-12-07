"""Self-hosted text embeddings with fastembed (ONNX on CPU). Nothing is sent to an outside service.

The model is downloaded once (from Hugging Face) into `cache_dir` and then runs offline. For a Matryoshka model such
as nomic-embed-text-v1.5 the first `dim` components are kept and re-normalised, so the database's vector(dim)
columns do not change. Models that need a task prefix get it here, so callers pass plain text.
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


class FastEmbedEmbedder:
    def __init__(self, model: str, dim: int, cache_dir: str | None = None, batch_size: int = 32):
        self.model_name = model
        self.dim = dim
        self.cache_dir = cache_dir
        self.batch_size = batch_size
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as exc:  # pragma: no cover - depends on the optional extra
                raise RuntimeError('AGORA_EMBEDDING_MODEL is set but fastembed is missing: '
                                   'pip install ".[embeddings]"') from exc
            self._model = TextEmbedding(self.model_name, cache_dir=self.cache_dir)
        return self._model

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        prefix = _PREFIXES.get(self.model_name, "")
        raw = self._load().embed([prefix + (t or "") for t in texts], batch_size=self.batch_size)
        out: list[list[float]] = []
        for vec in raw:
            values = [float(x) for x in list(vec)]
            if len(values) < self.dim:
                raise ValueError(f"{self.model_name} gives {len(values)} dimensions; AGORA_EMBEDDING_DIM is {self.dim}")
            cut = values[: self.dim]
            norm = math.sqrt(sum(x * x for x in cut))
            out.append([x / norm for x in cut] if norm else cut)
        return out
