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
import hashlib
import json
import os
import random
import statistics
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from agora.core import db as core_db
from agora.core import embeddings
from agora.core.db import cosine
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
        self.similarity_floor = getattr(inner, "similarity_floor", 0.0)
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
    unrelated_cosine: dict[str, float] = field(default_factory=dict)
    seconds_embedding: float = 0.0
    seconds_ranking: float = 0.0


# Memory bound for one embedding call. fastembed pads a batch to its longest text and attention memory grows with
# batch x length^2; nomic-embed-text-v1.5 accepts 8192 tokens, and batches of 32 long fingerprint texts asked for
# more than 20 GB on the test server (kernel OOM kill, 2026-12-10). Measured there: one text of 4096 tokens peaks
# at ~3.7 GB RSS, so the budget is one 4096-token text per call (one 8192-token text, which production would embed
# on its own through `embed_one`, did not fit in a 12 GB container).
TOKEN_BUDGET = 4096 ** 2
MAX_BATCH = 32


def est_tokens(text: str) -> int:
    """Conservative token estimate (about 3 characters per token; English abstracts run nearer 4.5)."""
    return len(text) // 3 + 1


def token_batches(texts: list[str], budget: int = TOKEN_BUDGET, max_batch: int = MAX_BATCH) -> list[list[str]]:
    """Group texts (sorted by length) so that batch size x (longest estimated tokens)^2 stays within `budget`;
    a text over the budget on its own goes alone."""
    out: list[list[str]] = []
    cur: list[str] = []
    for t in sorted(texts, key=len):
        longest = max(est_tokens(t), *(est_tokens(x) for x in cur)) if cur else est_tokens(t)
        if cur and (len(cur) + 1 > max_batch or (len(cur) + 1) * longest ** 2 > budget):
            out.append(cur)
            cur = []
        cur.append(t)
    if cur:
        out.append(cur)
    return out


# Progress of long embedding passes (hours on CPU): the CLI sets PROGRESS to its stderr logger; silent otherwise.
PROGRESS: Callable[[str], None] | None = None
PROGRESS_EVERY_S = 120.0


def _batch_embed(embedder: Embedder, texts: list[str]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    unique = list(dict.fromkeys(texts))
    t0 = last = time.monotonic()
    for chunk in token_batches(unique):
        for t, v in zip(chunk, embedder.embed(chunk), strict=True):
            out[t] = v
        now = time.monotonic()
        if PROGRESS is not None and (now - last >= PROGRESS_EVERY_S or len(out) == len(unique)):
            PROGRESS(f"embedded {len(out)}/{len(unique)} texts ({now - t0:.0f} s)")
            last = now
    return out


class MemoEmbedder:
    """Wraps the real model so that a text is embedded once per process (the main run and the cold-network
    run fingerprint the same texts); new texts are embedded in memory-bounded batches. With `disk_path` the
    vectors are also kept in a JSON file keyed by the text's SHA-256 (one file per system), so a later run that
    only changes ranking settings skips the hours of CPU embedding."""

    def __init__(self, inner: Embedder, disk_path: str | None = None) -> None:
        self.inner = inner
        self.dim = inner.dim
        self.similarity_floor = getattr(inner, "similarity_floor", 0.0)
        self.memo: dict[str, list[float]] = {}
        self.disk_path = disk_path
        self._disk: dict[str, list[float]] = {}
        if disk_path and os.path.exists(disk_path):
            with open(disk_path) as fh:
                self._disk = json.load(fh)

    def embed(self, texts: list[str]) -> list[list[float]]:
        for t in dict.fromkeys(texts):
            if t not in self.memo and (v := self._disk.get(_text_key(t))) is not None:
                self.memo[t] = v
        missing = [t for t in dict.fromkeys(texts) if t not in self.memo]
        if missing:
            fresh = _batch_embed(self.inner, missing)
            self.memo.update(fresh)
            if self.disk_path:
                self._disk.update({_text_key(t): v for t, v in fresh.items()})
                tmp = self.disk_path + ".tmp"
                with open(tmp, "w") as fh:
                    json.dump(self._disk, fh)
                os.replace(tmp, self.disk_path)
        return [self.memo[t] for t in texts]


def _text_key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def unrelated_pair_cosine(vectors: list[list[float]], pairs: int = 2000, seed: int = 7) -> dict[str, float]:
    """Cosine of random pairs of fingerprint vectors (most pairs in a slice never work together): the median is
    the model's similarity floor that `ranking.calibrate` needs."""
    if len(vectors) < 2:
        return {}
    rng = random.Random(seed)
    sims = []
    for _ in range(pairs):
        a, b = rng.sample(range(len(vectors)), 2)
        sims.append(cosine(vectors[a], vectors[b]))
    sims.sort()
    return {"median": round(statistics.median(sims), 4), "p10": round(sims[len(sims) // 10], 4),
            "p90": round(sims[(9 * len(sims)) // 10], 4), "n_pairs": len(sims)}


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
                vectors = {uid: fp.vector for uid in split.candidates
                           if (fp := fingerprint.get_fingerprint(db, uid)) is not None and fp.vector}
                with_vector = set(vectors)
                run.unrelated_cosine = unrelated_pair_cosine([vectors[u] for u in sorted(vectors)])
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
