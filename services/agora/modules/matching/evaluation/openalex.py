"""Build an evaluation dataset from a dense OpenAlex slice (HTTP, caching and key handling: see `oa_http`).

Never runs in tests (tests inject `httpx.MockTransport`). Polite by construction:
- every response is cached on disk (default `~/.cache/agora-matching-eval/http`, outside git) with the credentials
  stripped from the cache key and the file; a re-run reads the cache and sends nothing (`offline=True` refuses any
  request the cache cannot answer);
- at most one request per `min_interval` seconds (default 0.2 s, half of OpenAlex's 10/s limit);
- 429/5xx are retried with backoff (Retry-After honoured); a refused connection (proxy 403) or a 403 from
  OpenAlex stops the build at once (no retry, no workaround);
- the API key and contact address come from the integrations settings through `integrations.clients`
  (`openalex_auth_params()`), are sent as query parameters, and appear in no error, log line or cache file.
Selection uses only works BEFORE the cut-off (so the held-out window cannot influence who is evaluated), and each
chosen author's history is fetched completely or flagged incomplete (`history_complete`), never silently cut.
Stored: public bibliographic data only (work id, DOI, title, abstract, year, topics, co-author keys) and each
author's OpenAlex id / ORCID iD. No names, affiliations or e-mail addresses.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime

from .dataset import Dataset, dataset_from_dict
from .oa_http import (
    DEFAULT_BASE_URL,
    HISTORY_HARD_LIMIT,
    CacheMiss,
    HarnessHttpError,
    HostBlocked,
    OpenAlexHttp,
    PoliteCachingTransport,
    auth_status,
    default_inner_transport,
    fetch_history,
)
from .paths import DEFAULT_HOME

SliceClient = OpenAlexHttp  # name kept for callers; it is the harness's own helper, not an integrations client

__all__ = ["DEFAULT_BASE_URL", "DEFAULT_HOME", "CacheMiss", "HostBlocked", "PoliteCachingTransport", "SliceClient",
           "auth_status", "build_openalex_dataset", "default_inner_transport", "resolve_topics"]

WORK_FIELDS = ("doi", "title", "abstract", "year", "topics", "coauthor_keys")


def _tail(x: str | None) -> str:
    return (x or "").rsplit("/", 1)[-1]


def _orcid(x: str | None) -> str:
    return (x or "").replace("https://orcid.org/", "")


def resolve_topics(client: SliceClient, terms: list[str], per_term: int) -> list[dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for term in terms:
        for t in client.get_json("/topics", search=term, **{"per-page": per_term}).get("results", [])[:per_term]:
            tid = _tail(t.get("id"))
            if tid and tid not in out:
                out[tid] = {"id": tid, "name": t.get("display_name", ""),
                            "field": (t.get("field") or {}).get("display_name", "")}
    return list(out.values())


def build_openalex_dataset(client: OpenAlexHttp, terms: list[str], years: tuple[int, int], n_authors: int = 300,
                           topic_ids: list[str] | None = None, topics_per_term: int = 3, seed_pages: int = 10,
                           max_team_seed: int = 25, min_slice_works: int = 2, horizon: int = 2,
                           cutoff: int | None = None, max_works: int = HISTORY_HARD_LIMIT,
                           log: Callable[[str], None] = print) -> Dataset:
    """Dense slice: the `n_authors` people with the most works (small teams only) in the slice's topics, counted
    over the years BEFORE the cut-off only, each with their complete OpenAlex history (cursor paging, at most
    `max_works` works). An author whose history cannot be fetched completely stays in the file with
    `history_complete: false`; the split excludes such authors as queries and as positives."""
    cutoff = cutoff if cutoff is not None else years[1] - horizon + 1
    if cutoff - 1 < years[0]:
        raise ValueError("the cut-off leaves no pre-cut-off year to select authors from")
    topics = ([{"id": t, "name": "", "field": ""} for t in topic_ids] if topic_ids
              else resolve_topics(client, terms, topics_per_term))
    if not topics:
        raise RuntimeError("no OpenAlex topics resolved for the slice")
    log(f"topics: {', '.join(t['id'] + (' ' + t['name'] if t['name'] else '') for t in topics)}")
    sel = (years[0], cutoff - 1)  # selection years: nothing from the held-out window decides who is evaluated
    flt = f"primary_topic.id:{'|'.join(t['id'] for t in topics)},publication_year:{sel[0]}-{sel[1]}"
    counts: Counter[str] = Counter()
    orcids: dict[str, str] = {}
    cursor: str | None = "*"
    seed_works = 0
    for _ in range(seed_pages):
        if not cursor:
            break
        data = client.get_json("/works", filter=flt, select="id,publication_year,authorships", cursor=cursor,
                               **{"per-page": 200})
        for w in data.get("results", []):
            seed_works += 1
            auths = w.get("authorships") or []
            if len(auths) > max_team_seed:
                continue
            for a in auths:
                au = a.get("author") or {}
                if aid := _tail(au.get("id")):
                    counts[aid] += 1
                    if au.get("orcid"):
                        orcids[aid] = _orcid(au["orcid"])
        cursor = (data.get("meta") or {}).get("next_cursor")
    chosen = [a for a, n in sorted(counts.items(), key=lambda x: (-x[1], x[0])) if n >= min_slice_works][:n_authors]
    log(f"seed works ({sel[0]}-{sel[1]}): {seed_works}; authors seen: {len(counts)}; chosen: {len(chosen)}")
    authors, failed, incomplete = [], 0, 0
    for i, aid in enumerate(chosen, 1):
        try:
            h = fetch_history(client, aid, hard_limit=max_works)
        except HarnessHttpError as exc:
            failed += 1
            log(f"  {aid}: skipped ({exc})")
            continue
        except (ValueError, KeyError) as exc:
            failed += 1
            log(f"  {aid}: skipped ({type(exc).__name__})")
            continue
        incomplete += not h.complete
        slim = [{"id": w.get("external_id", ""), **{k: w.get(k) for k in WORK_FIELDS}} for w in h.works]
        authors.append({"id": aid, "keys": [aid] + ([orcids[aid]] if aid in orcids else []), "works": slim,
                        "n_works_fetched": h.n_fetched, "n_works_total": h.n_total, "history_complete": h.complete,
                        "history_note": h.reason})
        if i % 25 == 0:
            log(f"  fetched {i}/{len(chosen)} authors")
    log(f"histories: {len(authors) - incomplete} complete, {incomplete} incomplete (excluded at evaluation), "
        f"{failed} failed")
    meta = {"source": "openalex", "synthetic": False, "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "slice": f"OpenAlex primary topics {', '.join(t['name'] or t['id'] for t in topics)}; authors chosen by "
                     f"works in {sel[0]}-{sel[1]} (before the cut-off {cutoff}); top {len(authors)} by those works",
            "topics": topics, "seed_years": list(years), "selection_years": list(sel), "seed_works": seed_works,
            "authors_failed": failed, "authors_incomplete_history": incomplete, "history_hard_limit": max_works,
            "cutoff_hint": cutoff, "horizon_hint": horizon,
            "client": "agora.modules.matching.evaluation.oa_http (credentials via integrations.clients)",
            "data": "public bibliographic data only: work ids, DOIs, titles, abstracts, years, topics, co-author keys"}
    return dataset_from_dict({"meta": meta, "authors": authors})
