"""Functions other modules may call."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import service


def search_datasets(db: Session, searcher_id: str, text: str, modality: str | None = None,
                    organism: str | None = None) -> dict:
    """No-names search: {"search_id", "count", "datasets": [{"ref", modality, organism, size_bucket, conditions,
    access_terms}]}. Groups are never named; use `ref` with the request route."""
    return service.search(db, searcher_id, text, modality, organism)
