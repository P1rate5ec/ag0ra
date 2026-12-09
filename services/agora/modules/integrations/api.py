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


def _merge(kept: dict[str, Any], d: dict[str, Any]) -> None:
    """Merge a duplicate (same DOI) into `kept`. Verified only if one of the rows is verified (H3: an unflagged row
    is not proof). Co-author keys and topics are facts shown to others, so they come only from the rows of the
    record's own standing: a verified record never takes them from an unverified duplicate (no laundering)."""
    if len(d["abstract"]) > len(kept["abstract"]):
        kept["abstract"] = d["abstract"]  # text only feeds the member's own vector
    k_ok, d_ok = kept["unverified"] is False, d["unverified"] is False
    if d_ok and not k_ok:  # the verified row replaces the unverified one's labels
        kept["topics"], kept["coauthor_keys"] = list(d["topics"]), list(d["coauthor_keys"])
    elif d_ok == k_ok:
        kept["topics"] = kept["topics"] or d["topics"]
        kept["coauthor_keys"] = sorted(set(kept["coauthor_keys"]) | set(d["coauthor_keys"]))
    kept["unverified"] = not (k_ok or d_ok)


def works_for(db: Session, user_id: str) -> list[dict[str, Any]]:
    """My imported works, de-duplicated by DOI across sources (the richer record wins). Every dict carries
    `unverified` (True unless a verified source matched the signed-in ORCID iD). Works of a claim whose identity
    another member verified are left out (verified ownership wins; the claimant still sees them on their own list)."""
    seen: dict[str, dict[str, Any]] = {}
    out: list[dict[str, Any]] = []
    superseded = service.superseded_sources(db, user_id)
    for w in service.list_works(db, user_id):
        if w.unverified is not False and w.source in superseded:
            continue
        d = service.work_dict(w)
        key = w.doi
        if key and key in seen:
            _merge(seen[key], d)
            continue
        if key:
            seen[key] = d
        out.append(d)
    return out


def coauthor_keys(db: Session, user_id: str) -> set[str]:
    """Every co-author key on the member's works, VERIFIED OR NOT (conflict-of-interest checks want the wider set;
    a caller using co-authorship as a credential must filter `works_for` on `unverified` itself)."""
    keys: set[str] = set()
    for w in service.list_works(db, user_id):
        keys.update(w.coauthor_keys or [])
    return keys


def own_author_keys(db: Session, user_id: str) -> set[str]:
    """The member's own author keys, normalised (lower case, no orcid.org / openalex.org prefix): the account ids
    of their author-identity connections (orcid, openalex, semanticscholar; claimed ones included, with the ORCID
    iD OpenAlex ties to a claimed page) plus their signed-in ORCID iD. Not proof of identity: for telling a member's
    own key apart from their co-authors' (matching), never for crediting them."""
    keys = {service.signed_in_orcid(db, user_id) or ""}
    for c in db.execute(select(IntegrationConnection).where(
            IntegrationConnection.user_id == user_id,
            IntegrationConnection.source.in_(("orcid", "openalex", "semanticscholar")))).scalars():
        keys |= {c.account_id or "", c.linked_orcid or ""}
    return {k for k in (_norm_key(x) for x in keys) if k}


def _norm_key(k: str) -> str:
    s = (k or "").strip()
    for prefix in ("https://orcid.org/", "http://orcid.org/", "https://openalex.org/", "http://openalex.org/"):
        if s.lower().startswith(prefix):
            s = s[len(prefix):]
    return s.lower()


def openalex_client() -> Any:
    """The configured OpenAlex client (an empty fake unless AGORA_INTEGRATIONS_LIVE=1; a test override if set).
    Raises settings.IntegrationsConfigError in production without a real contact address."""
    return get_client("openalex")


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
        try:
            client = get_client(source)
            return getattr(client, method)(ident) if client else None
        except (httpx.HTTPError, ValueError, KeyError, RuntimeError):  # RuntimeError: IntegrationsConfigError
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

    try:
        client = get_client("arxiv")
        return client.search_new(query, since) if client else []
    except (httpx.HTTPError, ValueError, RuntimeError):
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
    return {"connections": [service.conn_dict(c) | {"linked_orcid": c.linked_orcid} for c in conns],
            "works": [service.work_dict(w) for w in service.list_works(db, user_id)]}


def delete_user_data(db: Session, user_id: str) -> None:
    service.delete_all(db, user_id)


def verified_orcid(db: Session, user_id: str) -> str | None:
    """The ORCID iD from the member's ORCID sign-in, or None."""
    return service.verified_orcid(db, user_id)


def import_verified_works(db: Session, user_id: str, sources: tuple[str, ...] = service.VERIFIED_SOURCES) -> dict[str, Any]:
    """Connect + sync ORCID/OpenAlex with the signed-in ORCID iD only. Raises service.IntegrationError (409) without one."""
    return service.import_verified(db, user_id, list(sources))
