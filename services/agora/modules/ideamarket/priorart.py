"""Prior-art check behind a small client class. The default client is local (no network): it compares the
idea's public title + teaser with other teasers and the owner-side corpus using agora.core.embeddings.
A real client (OpenAlex, patent search) would implement the same `similar` method; none is wired in."""
from __future__ import annotations

from typing import Protocol

import numpy as np

from agora.core import embeddings


class PriorArtClient(Protocol):
    def similar(self, text: str, limit: int = 5) -> list[dict]:
        """[{title, source, score 0..1}] most similar known items, best first."""
        ...


def _cos(a: list[float], b: list[float]) -> float:
    va, vb = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    return float(va @ vb / denom) if denom else 0.0


class LocalPriorArtClient:
    """Compares against an in-memory corpus [{title, text, source}] (other teasers, passed in per call)."""

    def __init__(self, corpus: list[dict] | None = None):
        self.corpus: list[dict] = list(corpus or [])
        self.calls: list[str] = []

    def similar(self, text: str, limit: int = 5) -> list[dict]:
        self.calls.append(text[:80])
        if not self.corpus:
            return []
        vecs = embeddings.get_embedder().embed([text] + [c.get("text") or c.get("title", "") for c in self.corpus])
        out = [{"title": c.get("title", ""), "source": c.get("source", "agora"),
                "score": round(max(0.0, min(1.0, _cos(vecs[0], v))), 4)} for c, v in zip(self.corpus, vecs[1:])]
        return sorted(out, key=lambda r: r["score"], reverse=True)[:limit]


FakePriorArtClient = LocalPriorArtClient  # tests: FakePriorArtClient([{title, text}])
_client: PriorArtClient | None = None


def set_client(client: PriorArtClient | None) -> None:
    global _client
    _client = client


def get_client() -> PriorArtClient | None:
    return _client


def assess(similar: list[dict]) -> dict:
    top = max((float(s.get("score", 0.0)) for s in similar), default=0.0)
    return {"novelty": round(max(0.0, min(1.0, 1.0 - top)), 4), "similar": similar}
