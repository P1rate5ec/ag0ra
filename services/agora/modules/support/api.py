"""Functions other modules may call."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import service


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    """The member's own tickets and messages (staff author ids left out), for the account data export."""
    return service.export_user_data(db, user_id)


def open_ticket_count(db: Session, user_id: str) -> int:
    """How many of the member's tickets are not closed."""
    return sum(1 for t in service.list_mine(db, user_id) if t.status != "closed")
