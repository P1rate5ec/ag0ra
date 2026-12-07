"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import service


def search(db: Session, viewer_id: str, q: str, kind: str = "all", limit: int = 20) -> dict[str, Any]:
    """Same result as GET /v1/search for `viewer_id` (same privacy rules, no rate limit)."""
    return service.search(db, viewer_id, q, kind, limit)
