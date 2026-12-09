"""Small httpx clients, one per source, with an injectable transport.

Every `fetch_works` returns normalised dicts: external_id, doi, title, abstract, year, topics, coauthor_keys,
references, cited_by_count, url. Endpoint shapes are written from the public docs and are NOT verified against
the live services (no network in the build); see README.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, ClassVar

import httpx
from defusedxml import ElementTree as ET

from . import ids, settings


def user_agent() -> str:
    """Identifies Agora with the operator's real contact address; no address configured (dev only) sends none."""
    contact = settings.contact_email()
    return "Agora/0.1 (research collaboration app" + (f"; mailto:{contact})" if contact else ")")

MAX_PAGES = 3


def clean_doi(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    v = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", v)
    v = re.sub(r"^doi:\s*", "", v)
    return v if v.startswith("10.") else None


def strip_tags(text: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def norm_work(**kw: Any) -> dict[str, Any]:
    w: dict[str, Any] = {"external_id": "", "doi": None, "title": "", "abstract": "", "year": None, "topics": [],
                         "coauthor_keys": [], "references": [], "cited_by_count": 0, "url": None}
    w.update(kw)
    w["doi"] = clean_doi(w["doi"])
    w["title"] = strip_tags(w["title"])[:1000]
    w["abstract"] = strip_tags(w["abstract"])[:8000]
    return w


class BaseClient:
    base_url = ""
    headers: ClassVar[dict[str, str]] = {}

    def __init__(self, transport: httpx.BaseTransport | None = None, timeout: float = 15.0, **headers: str) -> None:
        self._http = httpx.Client(transport=transport, timeout=timeout, base_url=self.base_url,
                                  headers={"User-Agent": user_agent(), **self.headers, **headers}, follow_redirects=False)

    def _get(self, path: str, **params: Any) -> httpx.Response:
        r = self._http.get(path, params={k: v for k, v in params.items() if v is not None})
        r.raise_for_status()
        return r

    # Interface (subclasses override what they support)
    def fetch_works(self, account_id: str, **opts: Any) -> list[dict[str, Any]]:
        return []

    def lookup_doi(self, doi: str) -> dict[str, Any] | None:
        return None

    def lookup_arxiv(self, arxiv_id: str) -> dict[str, Any] | None:
        return None

    def search_new(self, query: str, since: datetime | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return []

    def search_authors(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        return []

    def author_orcid(self, author_id: str) -> str | None:
        return None


def _paper(w: dict[str, Any], authors: list[str], arxiv_id: str | None = None) -> dict[str, Any]:
    return {"title": w["title"], "abstract": w["abstract"], "authors": authors, "year": w["year"], "doi": w["doi"],
            "arxiv_id": arxiv_id, "url": w["url"]}


class OrcidClient(BaseClient):
    base_url = "https://pub.orcid.org/v3.0"
    headers: ClassVar[dict[str, str]] = {"Accept": "application/json"}

    def fetch_works(self, account_id: str, **opts: Any) -> list[dict[str, Any]]:
        if not ids.is_canonical_orcid(account_id):  # validated in service.connect; never reaches the URL otherwise
            raise ValueError("not a validated ORCID iD")
        data = self._get(f"/{account_id}/works").json()
        out = []
        for group in data.get("group", []):
            for s in group.get("work-summary", [])[:1]:  # first summary = preferred version of the group
                ext_ids = {e.get("external-id-type"): e.get("external-id-value")
                           for e in (s.get("external-ids") or {}).get("external-id", [])}
                year = (((s.get("publication-date") or {}).get("year")) or {}).get("value")
                title = (((s.get("title") or {}).get("title")) or {}).get("value", "")
                out.append(norm_work(external_id=f"orcid:{s.get('put-code')}", doi=ext_ids.get("doi"), title=title,
                                     year=int(year) if year and str(year).isdigit() else None,
                                     url=(s.get("url") or {}).get("value"), coauthor_keys=[]))
        return out


def openalex_auth_params() -> dict[str, str]:
    """Query parameters that identify Agora to OpenAlex, in ONE place.

    VERIFIED (help.openalex.org/api, read 2026-12): the API key is sent as the `api_key` query parameter.
    UNVERIFIED: `mailto` as the polite-pool contact is from older OpenAlex docs; the page read did not mention it
    (the contact also goes in the User-Agent). Check both against the current Authentication page before launch.
    """
    cfg = settings.load()
    out: dict[str, str] = {}
    key = cfg.openalex_api_key.get_secret_value().strip()
    if key:
        out["api_key"] = key
    contact = settings.contact_email()
    if contact:
        out["mailto"] = contact
    return out


class OpenAlexClient(BaseClient):
    base_url = "https://api.openalex.org"

    def _get(self, path: str, **params: Any) -> httpx.Response:
        return super()._get(path, **{**openalex_auth_params(), **params})

    @staticmethod
    def _abstract(inv: dict[str, list[int]] | None) -> str:
        if not inv:
            return ""
        slots: dict[int, str] = {}
        for word, positions in inv.items():
            for p in positions:
                slots[p] = word
        return " ".join(slots[i] for i in sorted(slots))

    def _parse(self, r: dict[str, Any]) -> dict[str, Any]:
        keys: list[str] = []
        for a in r.get("authorships") or []:
            au = a.get("author") or {}
            k = au.get("orcid") or au.get("id")
            if k:
                keys.append(k.rsplit("/", 1)[-1] if "openalex.org" in k else k.replace("https://orcid.org/", ""))
        topics = [{"name": t.get("display_name", ""), "field": ((t.get("field") or {}).get("display_name")
                  or (t.get("domain") or {}).get("display_name") or "")} for t in r.get("topics") or []]
        return norm_work(external_id=(r.get("id") or "").rsplit("/", 1)[-1], doi=r.get("doi"), title=r.get("title") or "",
                         abstract=self._abstract(r.get("abstract_inverted_index")), year=r.get("publication_year"),
                         topics=topics, coauthor_keys=keys, cited_by_count=r.get("cited_by_count") or 0,
                         references=[x.rsplit("/", 1)[-1] for x in r.get("referenced_works") or []][:300],
                         url=r.get("doi") or r.get("id"))

    def fetch_works(self, account_id: str, **opts: Any) -> list[dict[str, Any]]:
        """account_id: a validated OpenAlex author id (A123) or canonical ORCID iD; anything else is refused before any
        request, because the value goes into an OpenAlex filter (`|` means OR, `,` adds a filter)."""
        if ids.is_canonical_author(account_id):
            flt = f"author.id:{account_id}"
        elif ids.is_canonical_orcid(account_id):
            flt = f"author.orcid:https://orcid.org/{account_id}"
        else:
            raise ValueError("not a validated OpenAlex author id or ORCID iD")
        out, cursor = [], "*"
        for _ in range(MAX_PAGES):
            data = self._get("/works", filter=flt, **{"per-page": 100}, cursor=cursor).json()
            out += [self._parse(r) for r in data.get("results", [])]
            cursor = (data.get("meta") or {}).get("next_cursor")
            if not cursor:
                break
        return out

    def search_authors(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Author search for the member to pick their own page. Everything returned is untrusted third-party text."""
        data = self._get("/authors", search=query[:100], **{"per-page": min(limit, 10)}).json()
        out = []
        for a in data.get("results", [])[:limit]:
            aid = (a.get("id") or "").rsplit("/", 1)[-1]
            if not re.fullmatch(r"A\d+", aid):
                continue
            insts = a.get("last_known_institutions") or ([a["last_known_institution"]] if a.get("last_known_institution") else [])
            out.append({"id": aid, "display_name": strip_tags(a.get("display_name"))[:200],
                        "orcid": (a.get("orcid") or "").replace("https://orcid.org/", "") or None,
                        "works_count": int(a.get("works_count") or 0),
                        "institution": strip_tags((insts[0] or {}).get("display_name") if insts else "")[:200],
                        "topics": [strip_tags(t.get("display_name"))[:100] for t in (a.get("topics") or [])[:3]]})
        return out

    def author_orcid(self, author_id: str) -> str | None:
        """The ORCID iD OpenAlex ties to an author page, or None (unknown, invalid or the call failed)."""
        if not ids.is_canonical_author(author_id):
            return None
        try:
            data = self._get(f"/authors/{author_id}").json()
        except (httpx.HTTPError, ValueError):
            return None
        return ids.normalise_orcid(data.get("orcid") or "")

    def lookup_doi(self, doi: str) -> dict[str, Any] | None:
        try:
            r = self._get(f"/works/https://doi.org/{doi}").json()
        except httpx.HTTPStatusError:
            return None
        w = self._parse(r)
        return _paper(w, [(a.get("author") or {}).get("display_name", "") for a in r.get("authorships") or []])


class CrossrefClient(BaseClient):
    base_url = "https://api.crossref.org"

    def lookup_doi(self, doi: str) -> dict[str, Any] | None:
        try:
            m = self._get(f"/works/{doi}").json().get("message") or {}
        except httpx.HTTPStatusError:
            return None
        parts = ((m.get("issued") or {}).get("date-parts") or [[None]])[0]
        authors = [" ".join(x for x in (a.get("given"), a.get("family")) if x) or a.get("name", "") for a in m.get("author") or []]
        w = norm_work(external_id=m.get("DOI", doi), doi=m.get("DOI") or doi, title=(m.get("title") or [""])[0],
                      abstract=m.get("abstract"), year=parts[0] if parts else None, url=m.get("URL"))
        return _paper(w, authors)

    def fetch_works(self, account_id: str, **opts: Any) -> list[dict[str, Any]]:
        """account_id is unused; `dois` option lists DOIs to import."""
        out = []
        for d in (opts.get("dois") or [])[:100]:
            p = self.lookup_doi(clean_doi(d) or "")
            if p:
                out.append(norm_work(external_id=p["doi"] or d, doi=p["doi"], title=p["title"], abstract=p["abstract"],
                                     year=p["year"], url=p["url"]))
        return out


ATOM = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}


class ArxivClient(BaseClient):
    base_url = "https://export.arxiv.org"

    @staticmethod
    def parse_feed(xml: str) -> list[dict[str, Any]]:
        root = ET.fromstring(xml)
        out = []
        for e in root.findall("a:entry", ATOM):
            url = (e.findtext("a:id", "", ATOM) or "").strip()
            aid = re.sub(r"v\d+$", "", url.rsplit("/abs/", 1)[-1])
            published = e.findtext("a:published", "", ATOM) or ""
            doi = e.findtext("x:doi", None, ATOM)
            w = norm_work(external_id=aid, doi=doi, title=e.findtext("a:title", "", ATOM), abstract=e.findtext("a:summary", "", ATOM),
                          year=int(published[:4]) if published[:4].isdigit() else None, url=url,
                          topics=[{"name": c.get("term", ""), "field": "arXiv"} for c in e.findall("a:category", ATOM)])
            w["authors"] = [(a.findtext("a:name", "", ATOM) or "").strip() for a in e.findall("a:author", ATOM)]
            w["published"] = published
            out.append(w)
        return out

    def _query(self, search: str, limit: int) -> list[dict[str, Any]]:
        xml = self._get("/api/query", search_query=search, start=0, max_results=limit, sortBy="submittedDate",
                        sortOrder="descending").text
        return self.parse_feed(xml)

    def fetch_works(self, account_id: str, **opts: Any) -> list[dict[str, Any]]:
        """account_id: author name as used on arXiv (au: search)."""
        return self._query(f'au:"{account_id.replace(chr(34), "")}"', 100)

    def lookup_arxiv(self, arxiv_id: str) -> dict[str, Any] | None:
        xml = self._get("/api/query", id_list=arxiv_id, max_results=1).text
        items = self.parse_feed(xml)
        if not items or not items[0]["title"]:
            return None
        w = items[0]
        return _paper(w, w["authors"], arxiv_id=w["external_id"])

    def search_new(self, query: str, since: datetime | None = None, limit: int = 50) -> list[dict[str, Any]]:
        out = []
        for w in self._query(arxiv_search_expr(query), limit):
            if since is not None and w["published"]:
                pub = datetime.fromisoformat(w["published"])
                s = since if since.tzinfo else since.replace(tzinfo=pub.tzinfo)
                if pub <= s:
                    continue
            out.append(_paper(w, w["authors"], arxiv_id=w["external_id"]) | {"published": w["published"]})
        return out


def arxiv_search_expr(query: str) -> str:
    """'cs.LG' or 'stat.ML cs.LG' -> category query; anything else -> keyword query over all fields."""
    q = query.strip().replace('"', "")
    cats = q.split()
    if cats and all(re.fullmatch(r"[a-z\-]+\.[A-Za-z\-]+|[a-z]+-[a-z]+", c) for c in cats):
        return " OR ".join(f"cat:{c}" for c in cats)
    return f'all:"{q}"'
