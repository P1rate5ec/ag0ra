"""Functions other modules (and the job runner) may call."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from . import service
from .builtin.skillswap import reputation


def run_due_ticks(db: Session, now: datetime | None = None) -> int:
    return service.run_due_ticks(db, now)


def bot_directory(db: Session) -> list[dict[str, Any]]:
    return service.directory(db)


def teach_back_reputation(db: Session, user_id: str, group_id: str | None = None) -> int:
    """Number of completed teach-backs where `user_id` was the teacher."""
    return reputation(db, group_id, user_id)
