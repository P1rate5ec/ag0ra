"""Functions other modules (and the scheduler) may call."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from . import service


def run_preprint_watch(db: Session, now: datetime | None = None) -> dict:
    """Daily job (v1): new arXiv preprints vs. active fingerprints. Returns {"checked", "alerts"}."""
    return service.run_preprint_watch(db, now)


def run_overlap_check(db: Session, now: datetime | None = None) -> dict:
    """Daily job (v2): double-blind overlap between opted-in groups. Returns {"overlaps", "expired"}."""
    return service.run_overlap_check(db, now)


def run_daily(db: Session, now: datetime | None = None) -> dict:
    return service.run_daily(db, now)
