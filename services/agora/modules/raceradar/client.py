"""Reference fingerprinting code meant to run on the group's own machine or server, never on Agora.

The group computes a vector with the same public embedder Agora uses for preprints, plus SHA-256 hashes of
its distinctive keywords, and uploads only those. The draft text never leaves the group.
"""
from __future__ import annotations

import hashlib

from agora.core.embeddings import embed_one, tokenize


def keyword_hash(token: str) -> str:
    return hashlib.sha256(("raceradar:" + token.lower()).encode()).hexdigest()


def keyword_hashes(text: str) -> list[str]:
    return sorted({keyword_hash(t) for t in tokenize(text) if len(t) >= 4})


def fingerprint(text: str) -> dict:
    """{"vector": [...], "keyword_hashes": [...]} for a private draft."""
    return {"vector": embed_one(text), "keyword_hashes": keyword_hashes(text)}
