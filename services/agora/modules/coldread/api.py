"""What other modules / workers may call. See README.md."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from . import service


def maintenance(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Expire stale invitations and invite replacement readers (run hourly)."""
    return service.maintenance(db, now)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    return service.export_user_data(db, user_id)


def delete_user_data(db: Session, user_id: str) -> int:
    return service.delete_user_data(db, user_id)
