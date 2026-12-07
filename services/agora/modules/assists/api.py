"""What other modules may call (import lazily). See README.md."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import service


def give(db: Session, giver_id: str, receiver_id: str, text: str, context_kind: str | None = None,
         context_id: str | None = None, link: str | None = None) -> dict[str, Any]:
    """Create a signed, sealed assist (pending the receiver's acceptance). Raises HTTPException on rule failures."""
    return service.give(db, giver_id, receiver_id, text, context_kind, context_id, link)


def summary_for(db: Session, user_id: str) -> dict[str, Any]:
    """Profile summary of accepted, visible assists (count, by kind, by giver field, recent)."""
    return service.summary_for(db, user_id)


def verify(db: Session, assist_id: str) -> dict[str, Any]:
    return service.verify(db, assist_id)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    return service.export_user_data(db, user_id)


def delete_user_data(db: Session, user_id: str) -> int:
    return service.delete_user_data(db, user_id)
