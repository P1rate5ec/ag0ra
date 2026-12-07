"""What other modules (and the nightly worker) may call. See README.md."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from . import service


def find_loops(db: Session, now: datetime | None = None) -> list[str]:
    """Nightly job: propose new loops. Returns ids of the loops created."""
    return service.find_loops(db, now)


def loops_for(db: Session, user_id: str) -> list[dict[str, Any]]:
    return service.my_loops(db, user_id)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    return service.export_user_data(db, user_id)


def delete_user_data(db: Session, user_id: str) -> int:
    return service.delete_user_data(db, user_id)
