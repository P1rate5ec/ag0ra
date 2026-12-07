"""Functions other modules may call (If We Vanish)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from . import service


def deposit_status(db: Session, deposit_id: str) -> dict:
    """No permission check: callers must check the viewer's role."""
    return service.to_dict(db, service.get_deposit(db, deposit_id), None)


def check_heartbeats(db: Session, now: datetime | None = None) -> list[dict]:
    """Job (cron/worker): open missed-heartbeat triggers, close finished challenge windows. Idempotent."""
    return service.check_heartbeats(db, now)


def record_verification(db: Session, deposit_id: str, ok: bool, source: str) -> dict:
    """Referee / Neutral Ground confirms the deposit still runs."""
    return service.to_dict(db, service.record_verification(db, deposit_id, ok, source), None)


def delete_user_data(db: Session, user_id: str) -> None:
    service.delete_user_data(db, user_id)
