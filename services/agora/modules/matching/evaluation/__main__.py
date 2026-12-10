"""CLI: `python -m agora.modules.matching.evaluation {evaluate,build-dataset,synthetic} --help`."""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path

from .dataset import load_dataset, save_dataset
from .synthetic import build_synthetic

DEFAULT_OUT = Path("matching-eval-out")


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _quiet_logs() -> None:
    """The repo's log redaction on every logger and handler, and httpx's per-request INFO line (which prints the
    full URL, query string included) switched off: the OpenAlex key travels in that query string."""
    from agora.core.http import install_log_redaction

    install_log_redaction()
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _systems(names: list[str], model: str, vector_cache: str = ""):
    from agora.core.config import get_settings
    from agora.core.embeddings import HashingEmbedder

    from .evaluate import System

    s = get_settings()
    out = []
    for n in names:
        if n in ("random", "random-same-field"):
            out.append(System(n, "baseline", model="-"))
        elif n == "hashing":
            out.append(System(n, "production", HashingEmbedder(s.embedding_dim), "hashing-stand-in", s.embedding_dim))
        elif n == "model" or re.fullmatch(r"model-(cap|chunk)\d+", n):
            name = model or s.embedding_model
            if not name:
                out.append(System(n, "production", model="-", unavailable="no model: set AGORA_EMBEDDING_MODEL or "
                                                                           "--model"))
                continue
            try:
                import fastembed  # noqa: F401
            except ImportError:
                out.append(System(n, "production", model=name, dim=s.embedding_dim,
                                  unavailable='fastembed is not installed (pip install ".[embeddings]")'))
                continue
            from agora.core.embeddings_local import FastEmbedEmbedder

            from .harness import MemoEmbedder

            base = FastEmbedEmbedder(name, s.embedding_dim, cache_dir=s.embedding_cache_dir or None)
            label = name
            if n != "model":  # labelled variant: only the text that reaches the model changes (see variants.py)
                from .truncation import load_fastembed_tokenizer
                from .variants import ChunkAverageEmbedder, TokenCappedEmbedder

                kind, size = re.fullmatch(r"model-(cap|chunk)(\d+)", n).groups()  # type: ignore[union-attr]
                tok = load_fastembed_tokenizer(name, s.embedding_cache_dir or None)
                cls = TokenCappedEmbedder if kind == "cap" else ChunkAverageEmbedder
                base = cls(base, tok, int(size))  # type: ignore[assignment]
                label = (f"{name} (first {size} tokens only)" if kind == "cap"
                         else f"{name} ({size}-token chunks, vectors averaged)")
            disk = os.path.join(vector_cache, f"{n}.vectors.json") if vector_cache else None
            out.append(System(n, "production", MemoEmbedder(base, disk), label, s.embedding_dim))
        else:
            raise SystemExit(f"unknown system {n!r} (random, random-same-field, hashing, model, model-capN, model-chunkN)")
    return out


def cmd_evaluate(a: argparse.Namespace) -> int:
    if a.sim_floor is not None:
        from .. import ranking

        ranking.SIM_FLOOR = a.sim_floor
    from agora.main import load_modules

    from .evaluate import evaluate
    from .report import render_markdown, write_json

    load_modules()  # import every module's tables and handlers, as the app does
    ds = build_synthetic(seed=a.seed) if a.synthetic else load_dataset(a.dataset)
    cutoff = a.cutoff or ds.meta.get("cutoff_hint")
    if not cutoff:
        raise SystemExit("--cutoff is required for this dataset")
    if a.check_truncation:
        return cmd_truncation(a, ds, int(cutoff))
    result = evaluate(ds, _systems(a.systems.split(","), a.model, a.vector_cache), cutoff=int(cutoff), horizon=a.horizon,
                      max_team=a.max_team, min_pre_works=a.min_pre_works, reps=a.bootstrap, seed=a.seed,
                      max_queries=a.max_queries, prior_check=not a.no_prior_check, log=_log)
    out = Path(a.out)
    write_json(result, out / "result.json")
    md = render_markdown(result)
    (out / "report.md").write_text(md, encoding="utf-8")
    print(md)
    _log(f"wrote {out / 'result.json'} and {out / 'report.md'}")
    return 0


def cmd_truncation(a: argparse.Namespace, ds, cutoff: int) -> int:
    """Diagnostic only (no scoring): needs fastembed and the model; otherwise says so and stops."""
    from agora.core.config import get_settings
    from agora.core.embeddings_local import FastEmbedEmbedder

    from .dataset import temporal_split
    from .truncation import (
        load_fastembed_tokenizer,
        record_fingerprint_texts,
        render_truncation,
        truncation_report,
    )

    s = get_settings()
    name = a.model or s.embedding_model
    if not name:
        _log("truncation check skipped: no real model (set the embedding model setting or pass --model)")
        return 0
    try:
        import fastembed  # noqa: F401
        import tokenizers  # noqa: F401
    except ImportError:
        _log('truncation check skipped: fastembed is not installed (pip install ".[embeddings]")')
        return 0
    split = temporal_split(ds, cutoff=cutoff, horizon=a.horizon, max_team=a.max_team, min_pre_works=a.min_pre_works)
    texts = record_fingerprint_texts(split, a.truncation_sample, seed=a.seed)
    emb = FastEmbedEmbedder(name, s.embedding_dim, cache_dir=s.embedding_cache_dir or None)
    tok = load_fastembed_tokenizer(name, s.embedding_cache_dir or None)
    report = truncation_report(texts, emb, tok, full_cap=a.truncation_full_tokens or None,
                               max_compare=a.truncation_compare or None)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "truncation.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(render_truncation(report))
    return 0


def cmd_build(a: argparse.Namespace) -> int:
    from .oa_http import HarnessError, OpenAlexHttp, PoliteCachingTransport, auth_status
    from .openalex import DEFAULT_HOME, build_openalex_dataset

    st = auth_status(a.mailto)
    if not st["contact"]:
        _log("warning: no contact address (pass --mailto, or set the integrations contact address); "
             "OpenAlex asks API users for one")
    _log("OpenAlex API key: " + ("configured in the integrations settings; sent as a query parameter, never "
                                  "printed, logged or cached" if st["api_key"]
                                  else "none configured in the integrations settings; anonymous rate limits"))
    y0, y1 = (int(x) for x in a.years.split("-"))
    transport = PoliteCachingTransport(a.cache_dir or DEFAULT_HOME / "http", min_interval=a.min_interval,
                                       offline=a.offline)
    client = OpenAlexHttp(transport=transport, timeout=30.0, mailto=a.mailto)
    try:
        ds = build_openalex_dataset(client, [t.strip() for t in a.terms.split(",") if t.strip()], (y0, y1),
                                    n_authors=a.authors, topic_ids=[t for t in a.topic_ids.split(",") if t] or None,
                                    topics_per_term=a.topics_per_term, seed_pages=a.seed_pages, horizon=a.horizon,
                                    max_works=a.max_works, log=_log)
    except HarnessError as exc:  # texts of these errors never hold the key or the contact address
        _log(f"error: {exc}")
        return 1
    out = Path(a.out) if a.out else DEFAULT_HOME / "datasets" / f"openalex-{y0}-{y1}-{len(ds.authors)}.json"
    save_dataset(ds, out)
    _log(f"requests sent: {transport.sent}, cache hits: {transport.cache_hits}; wrote {out}")
    return 0


def cmd_synthetic(a: argparse.Namespace) -> int:
    save_dataset(build_synthetic(seed=a.seed), a.out)
    _log(f"wrote {a.out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m agora.modules.matching.evaluation",
                                description="Held-out co-author evaluation of Agora matching")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("evaluate", help="score production matching and baselines")
    src = e.add_mutually_exclusive_group(required=True)
    src.add_argument("--dataset", help="dataset JSON (from build-dataset)")
    src.add_argument("--synthetic", action="store_true", help="built-in synthetic fixture (harness check only)")
    e.add_argument("--systems", default="random,random-same-field,hashing,model")
    e.add_argument("--model", default="", help="fastembed model name (default: AGORA_EMBEDDING_MODEL)")
    e.add_argument("--cutoff", type=int, default=None, help="first held-out publication year")
    e.add_argument("--horizon", type=int, default=2)
    e.add_argument("--max-team", type=int, default=25)
    e.add_argument("--min-pre-works", type=int, default=2)
    e.add_argument("--bootstrap", type=int, default=1000)
    e.add_argument("--seed", type=int, default=7)
    e.add_argument("--max-queries", type=int, default=None)
    e.add_argument("--no-prior-check", action="store_true")
    e.add_argument("--check-truncation", action="store_true",
                   help="diagnostic only: token counts of fingerprint texts vs the model's limit and the cosine "
                        "of full vs first-512-token embeddings (needs fastembed and the model; no scoring is run)")
    e.add_argument("--truncation-sample", type=int, default=100, help="authors sampled by --check-truncation")
    e.add_argument("--truncation-full-tokens", type=int, default=0,
                   help="compare the first N tokens (not the whole text) with the first 512: whole ~8k-token texts "
                        "need >10 GB each on CPU")
    e.add_argument("--truncation-compare", type=int, default=0, help="embed at most N long texts for the cosine")
    e.add_argument("--vector-cache", default="", help="folder for model vectors (one JSON per system, keyed by text "
                   "SHA-256): a rerun that only changes ranking settings skips the embedding")
    e.add_argument("--sim-floor", type=float, default=None,
                   help="override the model's similarity floor in ranking.calibrate (experiments only)")
    e.add_argument("--out", default=str(DEFAULT_OUT))
    e.set_defaults(func=cmd_evaluate)
    b = sub.add_parser("build-dataset", help="pull a dense OpenAlex slice (network; cached on disk)")
    b.add_argument("--terms", default="bioinformatics,computational biology")
    b.add_argument("--topic-ids", default="", help="OpenAlex topic ids (T...), comma separated; overrides --terms")
    b.add_argument("--topics-per-term", type=int, default=3)
    b.add_argument("--years", default="2016-2023", help="slice years; the last --horizon years are held out "
                   "and not used to choose authors")
    b.add_argument("--horizon", type=int, default=2)
    b.add_argument("--authors", type=int, default=300)
    b.add_argument("--seed-pages", type=int, default=10, help="pages of 200 slice works used to pick authors")
    b.add_argument("--max-works", type=int, default=1000,
                   help="hard limit of works fetched per author; authors above it are flagged incomplete and "
                        "excluded at evaluation")
    b.add_argument("--mailto", default="")
    b.add_argument("--min-interval", type=float, default=0.2)
    b.add_argument("--cache-dir", default="")
    b.add_argument("--offline", action="store_true", help="answer only from the cache")
    b.add_argument("--out", default="")
    b.set_defaults(func=cmd_build)
    s = sub.add_parser("synthetic", help="write the synthetic fixture to a file")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--out", required=True)
    s.set_defaults(func=cmd_synthetic)
    a = p.parse_args(argv)
    _quiet_logs()
    from . import harness

    harness.PROGRESS = _log  # "embedded i/n texts" during long CPU embedding passes
    return int(a.func(a))


if __name__ == "__main__":
    raise SystemExit(main())
