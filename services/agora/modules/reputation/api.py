"""What other modules may call (import lazily). See README.md."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import awards, service


def radiants(db: Session, user_id: str) -> int:
    """Lifetime Radiants (credits minus reversals)."""
    return service.radiants(db, user_id)


def rank(db: Session, user_id: str) -> dict[str, Any]:
    """{"tier", "level", "name", "step", "steps", "radiants", "parsecs", "next_at", "next_name", "progress"}.
    Not visibility-filtered: use `visible_rank` for anything another member sees."""
    return service.rank(db, user_id)


def visible_rank(db: Session, user_id: str, viewer_id: str | None) -> dict[str, Any] | None:
    """Rank as `viewer_id` may see it ({"visible": False} when hidden; None for agents/unknown/blocked)."""
    return awards.public_view(db, user_id, viewer_id)


def recent_radiants(db: Session, user_id: str, days: int = 365) -> int:
    return service.recent_radiants(db, user_id, days)


def unlocks(db: Session, user_id: str) -> list[str]:
    """Abilities unlocked by Radiants earned in the last 12 months (proposal; e.g. "host_open_groups")."""
    return service.unlocks(db, user_id)


def export_user_data(db: Session, user_id: str) -> dict[str, Any]:
    return service.export_user_data(db, user_id)


def delete_user_data(db: Session, user_id: str) -> int:
    return service.delete_user_data(db, user_id)
