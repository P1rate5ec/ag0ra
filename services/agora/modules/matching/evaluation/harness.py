"""Run the PRODUCTION matching path on an evaluation split.

What is real: `fingerprint.refresh` (text assembly, MAX_WORKS, labels, embedding), `service.suggestions`
(`agora.core.db.nearest` retrieval with its POOL_FACTOR cut, exclusions, hard rules, `ranking.features`,
`ranking.score` with the weights stored in the database, i.e. DEFAULT_WEIGHTS on a fresh database) and the
embedder class. What is substituted: only the cross-module boundary `matching.deps` (profile, works, moderation,
requests), exactly as the module's tests do, so each author is a member with imported works and an empty profile.

Isolation: a private in-memory SQLite engine; the session is never committed (rolled back at the end), so no
event leaves the process even where Redis is configured, and the global engine is never touched.
"""
from __future__ import annotations

import contextlib
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from agora.core import db as core_db
from agora.core import embeddings
from agora.core.embeddings import Embedder
from agora.core.models import User

from .. import deps, fingerprint, service
from .. import models as _models  # noqa: F401  (registers the matching tables on Base.metadata)
from .dataset import Split


class RecordingEmbedder:
    """First pass: records the exact texts production asks to embed; returns zero vectors (no fingerprint search
    runs in this pass)."""

    def __init__(self, dim: int) -> None:
        self.dim = dim
        self.texts: list[str] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.texts.extend(texts)
        return [[0.0] * self.dim for _ in texts]


class CachedEmbedder:
    """Second pass: serves vectors computed in batches up front; embeds anything unexpected on demand."""

    def __init__(self, inner: Embedder, cache: dict[str, list[float]]) -> None:
        self.inner = inner
        self.dim = inner.dim
        self.cache = cache
        self.misses = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        missing = [t for t in texts if t not in self.cache]
        if missing:
            self.misses += len(missing)
            for t, v in zip(missing, self.inner.embed(missing), strict=True):
                self.cache[t] = v
        return [self.cache[t] for t in texts]


@contextlib.contextmanager
def use_embedder(embedder: Embedder) -> Iterator[None]:
    previous = getattr(embeddings, "_embedder", None)
    embeddings.set_embedder(embedder)
    try:
        yield
    finally:
        setattr(embeddings, "_embedder", previous)  # noqa: B010 - restore exactly, including "not created yet"


_DEPS = ("get_profile", "profile_text", "matchable_profile", "hidden_from_matching", "public_profile_text",
         "visible_profile", "works_for", "blocked_ids", "is_blocked", "connected_or_pending", "has_pending",
         "are_connected", "is_minor", "teen_pair_allowed")


@contextlib.contextmanager
def evaluation_world(split: Split, connected: dict[str, set[str]]) -> Iterator[None]:
    """Swap `matching.deps` for the evaluation population; restored on exit. `connected` = who counts as an
    existing Agora connection of whom (production then excludes them through its own filter)."""
    saved = {name: getattr(deps, name) for name in _DEPS}
    works = split.pre_works
    fakes: dict[str, Any] = {
        "get_profile": lambda db, uid: {},
        "profile_text": lambda db, uid: "",
        "matchable_profile": lambda db, uid: {},
        "hidden_from_matching": lambda db, uid: False,
        "public_profile_text": lambda db, uid: "",
        "visible_profile": lambda db, uid, viewer: {},
        "works_for": lambda db, uid: [dict(w) for w in works.get(uid, [])],
        "blocked_ids": lambda db, uid: set(),
        "is_blocked": lambda db, a, b: False,
        "connected_or_pending": lambda db, uid: set(connected.get(uid, set())),
        "has_pending": lambda db, a, b: False,
        "are_connected": lambda db, a, b: b in connected.get(a, set()),
        "is_minor": lambda db, uid: False,
        "teen_pair_allowed": lambda db, a, b: True,
    }
    for name, fn in fakes.items():
        setattr(deps, name, fn)
    try:
        yield
    finally:
        for name, fn in saved.items():
            setattr(deps, name, fn)


@dataclass
class ProductionRun:
    ks: tuple[int, ...]
    top: dict[str, dict[int, list[str]]] = field(default_factory=dict)  # query -> k -> suggestions(limit=k)
    full: dict[str, list[str]] = field(default_factory=dict)  # query -> suggestions(limit=all candidates)
    n_candidates: dict[str, int] = field(default_factory=dict)  # what the harness expects production to rank
    embedded_texts: list[str] = field(default_factory=list)
    n_fingerprints: int = 0
    cache_misses: int = 0
    seconds_embedding: float = 0.0
    seconds_ranking: float = 0.0


def _batch_embed(embedder: Embedder, texts: list[str], batch: int = 64) -> dict[str, list[float]]:
    unique = list(dict.fromkeys(texts))
    out: dict[str, list[float]] = {}
    for i in range(0, len(unique), batch):
        chunk = unique[i:i + batch]
        for t, v in zip(chunk, embedder.embed(chunk), strict=True):
            out[t] = v
    return out


def run_production(split: Split, embedder: Embedder, queries: list[str], ks: tuple[int, ...] = (10, 20),
                   prior_connected: bool = True) -> ProductionRun:
    """Fingerprint every candidate with `embedder`, then ask `service.suggestions` for each query."""
    connected = {a: split.prior.get(a, set()) for a in split.candidates} if prior_connected else {}
    engine = core_db.make_engine("sqlite+pysqlite:///:memory:")
    core_db.Base.metadata.create_all(engine)
    run = ProductionRun(ks=ks)
    db = Session(bind=engine, expire_on_commit=False)
    try:
        with evaluation_world(split, connected):
            for uid in split.candidates:
                db.add(User(id=uid, display_name=uid, status="active", is_agent=False, adult_confirmed=True,
                            age_checked=True))
            db.flush()
            recorder = RecordingEmbedder(embedder.dim)
            with use_embedder(recorder):
                for uid in split.candidates:
                    fingerprint.refresh(db, uid)
            run.embedded_texts = recorder.texts
            t0 = time.perf_counter()
            cached = CachedEmbedder(embedder, _batch_embed(embedder, [t for t in recorder.texts if t]))
            run.seconds_embedding = time.perf_counter() - t0
            with use_embedder(cached):
                for uid in split.candidates:
                    if fingerprint.refresh(db, uid) is not None:
                        run.n_fingerprints += 1
                with_vector = {uid for uid in split.candidates
                               if (fp := fingerprint.get_fingerprint(db, uid)) is not None and fp.vector}
                t0 = time.perf_counter()
                for q in queries:
                    expected = with_vector - {q} - connected.get(q, set())
                    run.n_candidates[q] = len(expected)
                    run.top[q] = {k: [c["user_id"] for c in service.suggestions(db, q, limit=k)] for k in ks}
                    run.full[q] = [c["user_id"] for c in service.suggestions(db, q, limit=max(1, len(expected)))]
                run.seconds_ranking = time.perf_counter() - t0
            run.cache_misses = cached.misses
    finally:
        db.rollback()
        db.close()
        engine.dispose()
    return run
