"""Functions other modules may call."""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import interview


def start_exit_interview(db: Session, group_id: str, leaver_id: str) -> str | None:
    """Start (or return the open) exit interview for a leaver. None for AI agents / unknown users."""
    iv = interview.start(db, group_id, leaver_id)
    return iv.id if iv else None


def approved_handovers(db: Session, group_id: str, viewer_id: str) -> list[dict]:
    """Approved handover documents of a group (viewer must be a member)."""
    return interview.group_handovers(db, group_id, viewer_id)
