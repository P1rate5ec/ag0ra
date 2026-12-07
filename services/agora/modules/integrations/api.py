"""Functions other modules may call (see README)."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import service
from .clients import clean_doi
from .clients_more import get_client
from .models import IntegrationConnection, IntegrationWork


def works_for(db: Session, user_id: str) -> list[dict[str, Any]]:
    """My imported works, de-duplicated by DOI across sources (the richer record wins)."""
    seen: dict[str, dict[str, Any]] = {}
    out: list[dict[str, Any]] = []
    for w in service.list_works(db, user_id):
        d = service.work_dict(w)
        key = w.doi
        if key and key in seen:
            kept = seen[key]
            if len(d["abstract"]) > len(kept["abstract"]):
                kept["abstract"] = d["abstract"]
            kept["topics"] = kept["topics"] or d["topics"]
            kept["coauthor_keys"] = sorted(set(kept["coauthor_keys"]) | set(d["coauthor_keys"]))
            continue
        if key:
            seen[key] = d
        out.append(d)
    return out


def coauthor_keys(db: Session, user_id: str) -> set[str]:
    keys: set[str] = set()
    for w in service.list_works(db, user_id):
        keys.update(w.coauthor_keys or [])
    return keys


_ARXIV_RE = re.compile(r"(?:arxiv(?:\.org/(?:abs|pdf)/|:)\s*)?((?:\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?)(?:\.pdf)?$", re.IGNORECASE)


def parse_identifier(identifier: str) -> tuple[str, str] | None:
    s = (identifier or "").strip()
    doi = clean_doi(s) if not s.lower().startswith(("arxiv", "http://arxiv", "https://arxiv")) else None
    if doi is None and re.search(r"doi\.org/", s, re.IGNORECASE):
        doi = clean_doi(s)
    if doi:
        return "doi", doi
    m = _ARXIV_RE.search(s)
    if m:
        return "arxiv", re.sub(r"v\d+$", "", m.group(1))
    return None


def resolve_paper(identifier: str) -> dict[str, Any] | None:
    """DOI or arXiv id/URL -> {title, abstract, authors, year, doi, arxiv_id, url}; None if unknown or the source is down."""
    parsed = parse_identifier(identifier)
    if not parsed:
        return None
    kind, ident = parsed
    import httpx

    def attempt(source: str, method: str) -> dict[str, Any] | None:
        client = get_client(source)
        try:
            return getattr(client, method)(ident) if client else None
        except (httpx.HTTPError, ValueError, KeyError):
            return None

    if kind == "arxiv":
        paper = attempt("arxiv", "lookup_arxiv")
        return {**paper, "arxiv_id": paper.get("arxiv_id") or ident} if paper else None
    paper = attempt("crossref", "lookup_doi")
    if paper is None or not paper.get("abstract"):  # Crossref often lacks abstracts: fill from OpenAlex
        alt = attempt("openalex", "lookup_doi")
        if paper is None:
            paper = alt
        elif alt and alt.get("abstract"):
            paper["abstract"] = alt["abstract"]
    if paper is None:
        return None
    return {"title": paper["title"], "abstract": paper.get("abstract", ""), "authors": paper.get("authors", []),
            "year": paper.get("year"), "doi": paper.get("doi") or ident, "arxiv_id": paper.get("arxiv_id"), "url": paper.get("url")}


def new_arxiv_papers(query: str, since: datetime | None = None) -> list[dict[str, Any]]:
    """New arXiv papers for a category ('cs.LG', 'cs.LG stat.ML') or keywords, newer than `since`. [] on failure."""
    import httpx

    client = get_client("arxiv")
    try:
        return client.search_new(query, since) if client else []
    except (httpx.HTTPError, ValueError):
        return []


def cited_by_users(db: Session, doi: str) -> list[str]:
    """Users in the network who authored or cite this DOI (by their imported works)."""
    d = clean_doi(doi)
    if not d:
        return []
    rows = db.execute(select(IntegrationWork).where(IntegrationWork.doi == d)).scalars().all()
    users = {r.user_id for r in rows}
    ids = {r.external_id for r in rows} | {d}
    for w in db.execute(select(IntegrationWork).where(IntegrationWork.source.in_(('openalex', 'semanticscholar')))).scalars():
        if ids & set(w.references or []):
            users.add(w.user_id)
    return sorted(users)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    conns = db.execute(select(IntegrationConnection).where(IntegrationConnection.user_id == user_id)).scalars()
    return {"connections": [service.conn_dict(c) for c in conns],
            "works": [service.work_dict(w) for w in service.list_works(db, user_id)]}


def delete_user_data(db: Session, user_id: str) -> None:
    service.delete_all(db, user_id)
