"""Paper metadata resolution. Prefers integrations.api.resolve_paper; falls back to a minimal client."""
from __future__ import annotations

from typing import Any, Protocol

from sqlalchemy.orm import Session

from .identifiers import PaperId


class PaperResolver(Protocol):
    def resolve(self, identifier: str) -> dict[str, Any] | None: ...


class FakePaperResolver:
    """Offline resolver for tests and dev: returns canned metadata by key, else None."""

    def __init__(self, papers: dict[str, dict[str, Any]] | None = None) -> None:
        self.papers = papers or {}
        self.calls: list[str] = []

    def resolve(self, identifier: str) -> dict[str, Any] | None:
        self.calls.append(identifier)
        return self.papers.get(identifier)


_resolver: PaperResolver | None = None


def set_resolver(r: PaperResolver | None) -> None:
    global _resolver
    _resolver = r


def _identifier_string(pid: PaperId) -> str:
    return f"arXiv:{pid.arxiv_id}" if pid.arxiv_id else (pid.doi or "")


def resolve_metadata(db: Session, pid: PaperId) -> dict[str, Any]:
    """Always returns a dict with at least doi/arxiv_id/url/title (title falls back to the identifier)."""
    ident = _identifier_string(pid)
    meta: dict[str, Any] | None = None
    try:
        if _resolver is not None:
            meta = _resolver.resolve(ident)
        else:
            from agora.modules.integrations.api import resolve_paper

            meta = resolve_paper(ident)
    except Exception:  # noqa: BLE001 - module missing or upstream failure: degrade
        meta = None
    meta = dict(meta or {})
    doi = (meta.get("doi") or pid.doi or "") or None
    arxiv_id = meta.get("arxiv_id") or pid.arxiv_id
    return {
        "title": str(meta.get("title") or ident)[:500],
        "abstract": str(meta.get("abstract") or "")[:6000],
        "authors": [str(a)[:200] for a in (meta.get("authors") or [])][:100],
        "year": meta.get("year"),
        "doi": doi.lower() if doi else None,
        "arxiv_id": arxiv_id.lower() if arxiv_id else None,
        "url": meta.get("url") or (f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else f"https://doi.org/{doi}"),
        "references": [str(r).lower() for r in (meta.get("references") or [])][:500],
        "links": [str(x) for x in (meta.get("links") or [])][:50],
        "resolved": bool(meta),
    }
