"""Phase 2 clients (Semantic Scholar, GitHub, Zotero), the fakes and the client registry."""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any, ClassVar

from . import ids, settings
from .clients import (
    ArxivClient,
    BaseClient,
    CrossrefClient,
    OpenAlexClient,
    OrcidClient,
    clean_doi,
    norm_work,
)


class SemanticScholarClient(BaseClient):
    base_url = "https://api.semanticscholar.org/graph/v1"

    def __init__(self, transport=None, api_key: str = "", **kw: Any) -> None:
        super().__init__(transport, **({"x-api-key": api_key} if api_key else {}), **kw)

    def fetch_works(self, account_id: str, **opts: Any) -> list[dict[str, Any]]:
        if not ids.valid_other_account("semanticscholar", account_id):
            raise ValueError("invalid account id")
        fields = "title,abstract,year,externalIds,citationCount,url,s2FieldsOfStudy,authors"
        data = self._get(f"/author/{account_id}/papers", fields=fields, limit=100).json()
        out = []
        for p in data.get("data", []):
            ext = p.get("externalIds") or {}
            topics = [{"name": f.get("category", ""), "field": f.get("category", "")} for f in p.get("s2FieldsOfStudy") or []]
            keys = [str(a["authorId"]) for a in p.get("authors") or [] if a.get("authorId")]
            out.append(norm_work(external_id=p.get("paperId", ""), doi=ext.get("DOI"), title=p.get("title") or "",
                                 abstract=p.get("abstract"), year=p.get("year"), topics=topics, coauthor_keys=keys,
                                 cited_by_count=p.get("citationCount") or 0, url=p.get("url")))
        return out


class GitHubClient(BaseClient):
    base_url = "https://api.github.com"
    headers: ClassVar[dict[str, str]] = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    def __init__(self, transport=None, token: str = "", **kw: Any) -> None:
        # OAuth token placeholder: public repos need no token; a user token (when OAuth is wired) raises rate limits.
        super().__init__(transport, **({"Authorization": f"Bearer {token}"} if token else {}), **kw)

    def fetch_works(self, account_id: str, **opts: Any) -> list[dict[str, Any]]:
        if not ids.valid_other_account("github", account_id):
            raise ValueError("invalid account id")
        repos = self._get(f"/users/{account_id}/repos", per_page=100, sort="pushed", type="owner").json()
        out = []
        for r in repos:
            if r.get("fork") or r.get("private"):
                continue
            lang = r.get("language") or "Software"
            topics = [{"name": t, "field": lang} for t in r.get("topics") or []] or [{"name": lang, "field": "Software"}]
            pushed = r.get("pushed_at") or ""
            out.append(norm_work(external_id=str(r.get("id")), title=r.get("full_name") or r.get("name", ""),
                                 abstract=r.get("description") or "", year=int(pushed[:4]) if pushed[:4].isdigit() else None,
                                 topics=topics, cited_by_count=r.get("stargazers_count") or 0, url=r.get("html_url")))
        return out


class ZoteroClient(BaseClient):
    base_url = "https://api.zotero.org"
    headers: ClassVar[dict[str, str]] = {"Zotero-API-Version": "3"}

    def __init__(self, transport=None, api_key: str = "", **kw: Any) -> None:
        super().__init__(transport, **({"Zotero-API-Key": api_key} if api_key else {}), **kw)

    def fetch_works(self, account_id: str, **opts: Any) -> list[dict[str, Any]]:
        if not ids.valid_other_account("zotero", account_id):
            raise ValueError("invalid account id")
        items = self._get(f"/users/{account_id}/items/top", format="json", limit=100).json()
        out = []
        for it in items:
            d = it.get("data") or {}
            if d.get("itemType") in ("attachment", "note"):
                continue
            date = d.get("date") or ""
            year = next((int(date[i:i + 4]) for i in range(max(len(date) - 3, 0)) if date[i:i + 4].isdigit()), None)
            out.append(norm_work(external_id=it.get("key", ""), doi=d.get("DOI"), title=d.get("title") or "",
                                 abstract=d.get("abstractNote"), year=year, url=d.get("url"),
                                 topics=[{"name": t.get("tag", ""), "field": ""} for t in d.get("tags") or []][:20]))
        return out


class FakeClient(BaseClient):
    """Canned responses for tests and dev. `works` maps account_id -> list of works ('*' = any account)."""

    def __init__(self, works: dict[str, list[dict[str, Any]]] | None = None, papers: dict[str, dict[str, Any]] | None = None,
                 new: list[dict[str, Any]] | None = None, authors: list[dict[str, Any]] | None = None) -> None:
        self.authors = authors or []
        self.works = works or {}
        self.papers = papers or {}  # keyed by lower-case doi or arxiv id
        self.new = new or []
        self.calls: list[tuple[str, Any]] = []

    def fetch_works(self, account_id: str, **opts: Any) -> list[dict[str, Any]]:
        self.calls.append(("fetch_works", account_id))
        return [norm_work(**w) for w in self.works.get(account_id, self.works.get("*", []))]

    def lookup_doi(self, doi: str) -> dict[str, Any] | None:
        return self.papers.get(doi.lower())

    def lookup_arxiv(self, arxiv_id: str) -> dict[str, Any] | None:
        return self.papers.get(arxiv_id)

    def search_new(self, query: str, since: datetime | None = None, limit: int = 50) -> list[dict[str, Any]]:
        self.calls.append(("search_new", query))
        return list(self.new)

    def search_authors(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        self.calls.append(("search_authors", query))
        return list(self.authors)[:limit]

    def author_orcid(self, author_id: str) -> str | None:
        self.calls.append(("author_orcid", author_id))
        return next((ids.normalise_orcid(a.get("orcid")) for a in self.authors if a.get("id") == author_id), None)


# Sources: name -> (client class, importable?). google_scholar is link-only: no client, no import.
SOURCES: dict[str, type[BaseClient] | None] = {
    "orcid": OrcidClient, "openalex": OpenAlexClient, "arxiv": ArxivClient, "semanticscholar": SemanticScholarClient,
    "crossref": CrossrefClient, "github": GitHubClient, "zotero": ZoteroClient, "google_scholar": None,
}
_overrides: dict[str, BaseClient] = {}


def set_client(source: str, client: BaseClient) -> None:
    _overrides[source] = client


def reset_clients() -> None:
    _overrides.clear()


def live() -> bool:
    return os.environ.get("AGORA_INTEGRATIONS_LIVE", "") == "1"


def get_client(source: str, **kw: Any) -> BaseClient | None:
    """Override > real client (only if AGORA_INTEGRATIONS_LIVE=1) > empty fake. `kw` goes to the real client (api_key, token)."""
    if source in _overrides:
        return _overrides[source]
    cls = SOURCES.get(source)
    if cls is None:
        return None
    if not live():
        return FakeClient()
    settings.require_config(True)  # production without a real contact address: fail clearly, never send a placeholder
    return cls(**kw)


__all__ = ["SOURCES", "FakeClient", "clean_doi", "get_client", "live", "reset_clients", "set_client"]
