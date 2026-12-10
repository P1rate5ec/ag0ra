"""HTTP for the OpenAlex dataset builder: polite caching transport, a secret-safe request helper, complete histories.

Key handling (the single description of it; docs and the CLI refer here):
- The integrations module owns the credentials. `integrations.clients.openalex_auth_params()` returns the
  `api_key` (from the integrations settings) and `mailto` (operator contact address) query parameters; this module
  adds them to each request BEFORE the transport, because that function is the only public way to get them. The
  transport never adds anything. It only REMOVES `api_key` and `mailto` from the URL before computing a cache key
  or writing a cache file, so neither is ever stored on disk.
- The secrets are therefore in the URL of every request that leaves the process. Every failure path in this module
  raises an error built from status, path and a query string with the secret parameters removed, and raises it
  outside the `except` block (no chained exception, no `__context__`): httpx's own errors quote the full URL.
- httpx logs every request URL at INFO. `OpenAlexHttp` therefore puts a scrubbing filter on the httpx loggers
  (it rewrites `api_key=`/`mailto=` values), and the CLI additionally installs the repo's log redaction and keeps
  those loggers at WARNING.

Uses no environment variable of its own. The one-line `_client()` is the only place that decides which integrations
client object is used (the public factory in `integrations.api` when it exists, else the class).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import ssl
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from agora.modules.integrations import clients as _clients

SECRET_PARAMS = ("api_key", "mailto")
DEFAULT_BASE_URL = "https://api.openalex.org"
HISTORY_SELECT = "id,doi,title,publication_year,abstract_inverted_index,topics,authorships"
HISTORY_HARD_LIMIT = 1000  # works per author; more than this and the author is reported as incomplete
HISTORY_PAGE = 200
_AUTHOR_ID = re.compile(r"^A\d+$")


class HarnessError(RuntimeError):
    """Base of the errors this package raises on purpose; their text never contains a secret."""


class HostBlocked(HarnessError):
    """The host refused us (proxy policy or HTTP 403). Do not retry or route around it."""


class CacheMiss(HarnessError):
    pass


class HarnessHttpError(HarnessError):
    """An OpenAlex request failed. Carries only status (or reason), path and the query without secret parameters."""

    def __init__(self, path: str, query: str, status: int | None = None, reason: str = "") -> None:
        self.path, self.query, self.status, self.reason = path, query, status, reason
        what = f"HTTP {status}" if status is not None else (reason or "request failed")
        super().__init__(f"OpenAlex {what} on {path}" + (f"?{query}" if query else ""))


def safe_query(params: dict[str, Any]) -> str:
    """Query string for messages: secret parameters (the key and the contact address) removed."""
    return "&".join(f"{k}={v}" for k, v in params.items() if k not in SECRET_PARAMS and v is not None)


def _client() -> Any:
    """The integrations OpenAlex client: the public factory `integrations.api.openalex_client` when it exists,
    otherwise the class from `integrations.clients` (the fallback until the factory ships)."""
    try:
        from agora.modules.integrations import api as integrations_api
    except ImportError:  # pragma: no cover - integrations is part of the same package
        integrations_api = None
    factory = getattr(integrations_api, "openalex_client", None)
    return factory() if callable(factory) else _clients.OpenAlexClient()


def _base_url() -> str:
    """Base URL from `_client()`. Where the integrations factory refuses to build a live client (production with no
    contact address configured) the harness still runs, against the public default, sending no contact."""
    from agora.modules.integrations.settings import IntegrationsConfigError

    try:
        client = _client()
    except IntegrationsConfigError:
        client = None
    return getattr(client, "base_url", "") or DEFAULT_BASE_URL


def auth_params() -> dict[str, str]:
    """`api_key` / `mailto` from the integrations settings, via the one public function that builds them."""
    return dict(_clients.openalex_auth_params())


def auth_status(mailto: str = "") -> dict[str, bool]:
    """Which credentials will be sent, for the CLI's honest startup line (never the values)."""
    p = auth_params()
    return {"api_key": "api_key" in p, "contact": bool(mailto or p.get("mailto"))}


def default_inner_transport() -> httpx.BaseTransport:
    """Plain transport that honours the environment's HTTPS proxy and CA bundle (an explicit transport otherwise
    ignores them)."""
    cafile = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    verify: ssl.SSLContext | bool = ssl.create_default_context(cafile=cafile) if cafile else True
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None
    return httpx.HTTPTransport(verify=verify, proxy=proxy)


def _clean(url: httpx.URL) -> httpx.URL:
    return url.copy_with(params=[(k, v) for k, v in url.params.multi_items() if k not in SECRET_PARAMS])


class PoliteCachingTransport(httpx.BaseTransport):
    """Disk cache (secrets stripped from keys and files), request spacing, retry with backoff on 429/5xx."""

    def __init__(self, cache_dir: str | Path, inner: httpx.BaseTransport | None = None, min_interval: float = 0.2,
                 max_retries: int = 3, offline: bool = False, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.cache_dir = Path(cache_dir)
        self.inner = inner
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.offline = offline
        self.sleep, self.clock = sleep, clock
        self._last = -1e9
        self.sent = 0
        self.cache_hits = 0

    @staticmethod
    def cache_key(url: httpx.URL) -> str:
        clean = _clean(url)
        return hashlib.sha256(str(clean.copy_with(params=sorted(clean.params.multi_items()))).encode()).hexdigest()

    def _path(self, url: httpx.URL) -> Path:
        key = self.cache_key(url)
        return self.cache_dir / key[:2] / f"{key}.json"

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        path = self._path(request.url)
        if path.exists():
            self.cache_hits += 1
            return httpx.Response(200, content=json.loads(path.read_text("utf-8"))["body"].encode(), request=request,
                                  headers={"content-type": "application/json"})
        if self.offline:
            raise CacheMiss(f"not cached (offline): {request.url.copy_with(params=None)}")
        if self.inner is None:
            self.inner = default_inner_transport()
        proxy_error = False
        for attempt in range(self.max_retries + 1):
            wait = self._last + self.min_interval - self.clock()
            if wait > 0:
                self.sleep(wait)
            self._last = self.clock()
            self.sent += 1
            try:
                resp = self.inner.handle_request(request)
                resp.read()
            except httpx.ProxyError:
                proxy_error = True
            if proxy_error:  # raised outside the except block: no chained exception that could quote the URL
                raise HostBlocked(f"{request.url.host} refused by the proxy; the host must be allowed")
            if resp.status_code == 403:
                raise HostBlocked(f"{request.url.host} answered 403 (host not allowed or API key refused)")
            if (resp.status_code == 429 or resp.status_code >= 500) and attempt < self.max_retries:
                ra = resp.headers.get("retry-after", "")
                self.sleep(float(ra) if ra.replace(".", "", 1).isdigit() else 2.0 ** (attempt + 1))
                continue
            break
        if resp.status_code == 200:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"url": str(_clean(request.url)), "fetched_at": datetime.now(UTC).isoformat(),
                                       "body": resp.text}), "utf-8")
            tmp.replace(path)
        return httpx.Response(resp.status_code, content=resp.content, request=request,
                              headers={"content-type": resp.headers.get("content-type", "application/json")})


class _SecretScrub(logging.Filter):
    _RE = re.compile(r"(?i)\b(api_key|mailto)=[^&\s\"']*")

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg, record.args = self._RE.sub(r"\1=[removed]", record.getMessage()), ()
        except Exception:  # noqa: BLE001 - never break logging, never leak
            record.msg, record.args = "[unformattable log record removed]", ()
        return True


_SCRUB = _SecretScrub()


def scrub_http_logs() -> None:
    """Idempotent: no httpx/httpcore log record can carry the key or the contact address."""
    for name in ("httpx", "httpcore"):
        lg = logging.getLogger(name)
        if _SCRUB not in lg.filters:
            lg.addFilter(_SCRUB)


class OpenAlexHttp:
    """GET JSON from OpenAlex with the credentials added and every failure reduced to a secret-free error.

    Own HTTP (not the integrations client's private `_get`): the slice and paging queries are not something the
    integrations client offers. `_client()` supplies the base URL; `openalex_auth_params()` the credentials."""

    def __init__(self, transport: httpx.BaseTransport | None = None, timeout: float = 30.0, mailto: str = "") -> None:
        scrub_http_logs()
        base = _base_url()
        self.mailto = mailto.strip()
        self._http = httpx.Client(transport=transport, timeout=timeout, base_url=base, follow_redirects=False,
                                  headers={"User-Agent": _clients.user_agent()})

    def get_json(self, path: str, **params: Any) -> dict[str, Any]:
        q = {k: v for k, v in params.items() if v is not None}
        auth = auth_params()
        if self.mailto:
            auth["mailto"] = self.mailto
        status: int | None = None
        reason = ""
        data: dict[str, Any] = {}
        try:
            r = self._http.get(path, params={**auth, **q})
            status = r.status_code
            r.raise_for_status()
            data = r.json()
            status = None
        except httpx.HTTPStatusError:
            reason = "error status"
        except httpx.RequestError as exc:
            status, reason = None, f"request failed ({type(exc).__name__})"
        except ValueError:
            status, reason = None, "response is not JSON"
        if reason:  # raised here, outside the except block, so nothing chains to an exception holding the URL
            raise HarnessHttpError(path, safe_query(q), status=status, reason=reason)
        return data


def parse_work(r: dict[str, Any]) -> dict[str, Any]:
    """OpenAlex work -> the normalised shape `OpenAlexClient._parse` produces (parity is asserted by a test)."""
    keys: list[str] = []
    for a in r.get("authorships") or []:
        au = a.get("author") or {}
        k = au.get("orcid") or au.get("id")
        if k:
            keys.append(k.rsplit("/", 1)[-1] if "openalex.org" in k else k.replace("https://orcid.org/", ""))
    topics = [{"name": t.get("display_name", ""), "field": ((t.get("field") or {}).get("display_name")
              or (t.get("domain") or {}).get("display_name") or "")} for t in r.get("topics") or []]
    inv = r.get("abstract_inverted_index") or {}
    slots = {p: word for word, positions in inv.items() for p in positions}
    abstract = " ".join(slots[i] for i in sorted(slots))
    return _clients.norm_work(external_id=(r.get("id") or "").rsplit("/", 1)[-1], doi=r.get("doi"),
                              title=r.get("title") or "", abstract=abstract, year=r.get("publication_year"),
                              topics=topics, coauthor_keys=keys)


@dataclass
class History:
    works: list[dict[str, Any]] = field(default_factory=list)
    n_fetched: int = 0
    n_total: int | None = None  # OpenAlex's own count for the author's works (meta.count)
    complete: bool = False
    reason: str = ""  # why it is incomplete


PAGE_PAGING_LIMIT = 10_000  # OpenAlex serves at most the first 10,000 results through page= paging


def iter_pages(http: OpenAlexHttp, path: str, per_page: int, max_pages: int,
               **params: Any) -> Iterator[tuple[list[dict[str, Any]], dict[str, Any]]]:
    """Yield (results, meta) page by page. With an API key: cursor paging. Without one OpenAlex refuses cursor
    paging past the first page (HTTP 401 "API key required for cursor paging", seen 2026-12-09), so `page=1, 2, ...`
    is used (first 10,000 results only); it stops at `meta.count` (or a short page when there is no count). An empty page with more
    expected ends the iteration too (the caller sees the shortfall against the count)."""
    keyed = "api_key" in auth_params()
    cursor: str | None = "*"
    seen = 0
    for page in range(1, max_pages + 1):
        if keyed:
            data = http.get_json(path, cursor=cursor, **{"per-page": per_page}, **params)
        else:
            if (page - 1) * per_page >= PAGE_PAGING_LIMIT:
                return
            data = http.get_json(path, page=page, **{"per-page": per_page}, **params)
        meta = data.get("meta") or {}
        results = data.get("results") or []
        seen += len(results)
        yield results, meta
        if not results:
            return
        if keyed:
            cursor = meta.get("next_cursor")
            if not cursor:
                return
        else:
            count = meta.get("count")
            if (seen >= count) if isinstance(count, int) else len(results) < per_page:
                return


def fetch_history(http: OpenAlexHttp, author_id: str, hard_limit: int = HISTORY_HARD_LIMIT,
                  per_page: int = HISTORY_PAGE) -> History:
    """Every work OpenAlex lists for the author (see `iter_pages`), up to `hard_limit` works, deduplicated by id.

    Complete only when paging ran out AND the number fetched reaches OpenAlex's own count. Anything else
    (hard limit hit, count mismatch or an empty page before the count) is reported as incomplete: the caller must
    not use such an author, because a missing pre-cut-off work can hide a prior co-author."""
    if not _AUTHOR_ID.match(author_id):
        raise ValueError("not an OpenAlex author id")
    h = History()
    ids: set[str] = set()
    for results, meta in iter_pages(http, "/works", per_page, hard_limit // per_page + 2,
                                    filter=f"author.id:{author_id}", select=HISTORY_SELECT):
        if h.n_total is None and isinstance(meta.get("count"), int):
            h.n_total = meta["count"]
        for r in results:
            w = parse_work(r)
            if w.get("external_id") and w["external_id"] in ids:
                continue
            ids.add(w.get("external_id") or "")
            h.works.append(w)
        h.n_fetched = len(h.works)
        if h.n_fetched >= hard_limit and (h.n_total is None or h.n_total > h.n_fetched):
            h.reason = f"hard limit of {hard_limit} works reached"
            return h
    if h.n_total is not None and h.n_fetched < h.n_total:
        h.reason = f"fetched {h.n_fetched} of {h.n_total} works"
        return h
    h.complete = True
    return h
