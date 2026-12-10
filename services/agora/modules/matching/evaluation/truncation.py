"""`evaluate --check-truncation`: are long fingerprint texts silently cut by the embedding model?

Production concatenates the profile and up to 30 abstracts into one string (`fingerprint.py`). Embedding models
cut their input at a token limit (fastembed models commonly at 512). This diagnostic takes the exact texts the
harness hands to the embedder for a sample of authors and reports
- token counts (median, p95, max) against the tokenizer's own maximum length, and the share of texts over it;
- the cosine between the embedding of the full text and of the text cut to its first `cut` tokens (default 512).
Reading it: a share over the model maximum above 0 means the model never sees the tail of those texts. A cosine
well below 1 means the tail changes the vector, so where the model's limit is larger than `cut` the tail matters;
where the model cuts at `cut` itself the cosine is ~1 BY CONSTRUCTION and only the token counts show the loss.

The maths is pure and tested with a fake embedder and tokenizer. Loading the real tokenizer needs fastembed and
the model files (unverified here: it reaches into fastembed's `TextEmbedding.model.tokenizer`).
"""
from __future__ import annotations

import math
import random
import statistics
from typing import Any, Protocol

from sqlalchemy.orm import Session

from agora.core import db as core_db
from agora.core.embeddings import Embedder
from agora.core.models import User

from .. import fingerprint
from .dataset import Split
from .harness import RecordingEmbedder, _batch_embed, evaluation_world, use_embedder

DEFAULT_CUT = 512


class TokenizerLike(Protocol):
    max_length: int  # the model's own limit; 0 when unknown

    def encode(self, text: str) -> list[int]: ...

    def decode(self, ids: list[int]) -> str: ...


def percentile(xs: list[float], q: float) -> float:
    s = sorted(xs)
    if not s:
        return float("nan")
    pos = q * (len(s) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def cosine(a: list[float], b: list[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb) if na and nb else float("nan")


def truncation_report(texts: list[str], embedder: Embedder, tokenizer: TokenizerLike,
                      cut: int = DEFAULT_CUT, full_cap: int | None = None,
                      max_compare: int | None = None) -> dict[str, Any]:
    """`full_cap`: compare the first `full_cap` tokens (not the whole text) with the first `cut`, where whole texts
    do not fit in memory; `max_compare`: embed at most this many long texts (the first ones; token counts still
    cover every text)."""
    texts = [t for t in texts if t]
    if not texts:
        return {"n_texts": 0}
    ids = [tokenizer.encode(t) for t in texts]
    counts = [len(x) for x in ids]
    limit = tokenizer.max_length or None
    long_idx = [i for i, c in enumerate(counts) if c > cut]
    n_over_cut = len(long_idx)
    cos: list[float] = []
    if long_idx:
        long_idx = long_idx[:max_compare] if max_compare else long_idx
        full_texts = [texts[i] if not full_cap or len(ids[i]) <= full_cap else tokenizer.decode(ids[i][:full_cap])
                      for i in long_idx]
        short_texts = [tokenizer.decode(ids[i][:cut]) for i in long_idx]
        vecs = _batch_embed(embedder, full_texts + short_texts)  # memory-bounded: long texts go one at a time
        full, short = [vecs[t] for t in full_texts], [vecs[t] for t in short_texts]
        cos = [cosine(a, b) for a, b in zip(full, short, strict=True)]
    return {
        "n_texts": len(texts), "cut_tokens": cut, "full_side_tokens": full_cap, "model_max_length": limit,
        "tokens": {"median": statistics.median(counts), "p95": percentile([float(c) for c in counts], 0.95),
                   "max": max(counts)},
        "share_over_cut": round(n_over_cut / len(texts), 4),
        "share_over_model_max": round(sum(c > limit for c in counts) / len(texts), 4) if limit else None,
        "n_compared": len(cos),
        "cosine_full_vs_cut": ({"median": statistics.median(cos), "mean": statistics.fmean(cos), "min": min(cos),
                                "p5": percentile(cos, 0.05)} if cos else None),
    }


def render_truncation(r: dict[str, Any]) -> str:
    if not r.get("n_texts"):
        return "truncation check: no fingerprint text to inspect"
    t, c = r["tokens"], r.get("cosine_full_vs_cut")
    lines = [f"truncation check on {r['n_texts']} fingerprint texts",
             (f"  tokens: median {t['median']:g}, p95 {t['p95']:.0f}, max {t['max']}; model max length "
              f"{r['model_max_length'] or 'unknown'}"),
             f"  over {r['cut_tokens']} tokens: {r['share_over_cut']:.1%}; over the model max: "
             + (f"{r['share_over_model_max']:.1%}" if r["share_over_model_max"] is not None else "unknown")]
    side = f"first {r['full_side_tokens']} tokens" if r.get("full_side_tokens") else "full text"
    lines.append(f"  cosine({side}, first {r['cut_tokens']} tokens), {r['n_compared']} long texts: "
                 + (f"median {c['median']:.3f}, p5 {c['p5']:.3f}, min {c['min']:.3f}" if c else "none over the cut"))
    lines.append("  (a cosine near 1 with texts over the model max means the model already cuts them itself: the "
                 "tail is invisible)")
    return "\n".join(lines)


def record_fingerprint_texts(split: Split, sample: int, seed: int = 0) -> list[str]:
    """The exact texts production would embed for a sample of candidates (no real embedding is run)."""
    ids = sorted(random.Random(seed).sample(split.candidates, min(sample, len(split.candidates))))
    engine = core_db.make_engine("sqlite+pysqlite:///:memory:")
    core_db.Base.metadata.create_all(engine)
    db = Session(bind=engine, expire_on_commit=False)
    try:
        with evaluation_world(split, {}):
            for uid in ids:
                db.add(User(id=uid, display_name=uid, status="active", is_agent=False, adult_confirmed=True,
                            age_checked=True))
            db.flush()
            rec = RecordingEmbedder(256)
            with use_embedder(rec):
                for uid in ids:
                    fingerprint.refresh(db, uid)
            return [t for t in rec.texts if t]
    finally:
        db.rollback()
        db.close()
        engine.dispose()


class HFTokenizerAdapter:
    """Wraps a `tokenizers.Tokenizer` COPY (the model's own tokenizer is left untouched) with truncation and
    padding off, so lengths are the real untruncated ones."""

    def __init__(self, tok: Any) -> None:
        from tokenizers import Tokenizer

        trunc = getattr(tok, "truncation", None)
        self.max_length = int(trunc["max_length"]) if trunc and trunc.get("max_length") else 0
        self._tok = Tokenizer.from_str(tok.to_str())
        self._tok.no_truncation()
        self._tok.no_padding()

    def encode(self, text: str) -> list[int]:
        return list(self._tok.encode(text, add_special_tokens=False).ids)

    def decode(self, ids: list[int]) -> str:
        return str(self._tok.decode(ids))


def load_fastembed_tokenizer(model: str, cache_dir: str | None) -> TokenizerLike:  # pragma: no cover - needs model
    from fastembed import TextEmbedding

    return HFTokenizerAdapter(TextEmbedding(model, cache_dir=cache_dir).model.tokenizer)
