"""Functions other modules may call, and the module's periodic job."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.jobs import DAY

from . import service


def run_nightly(db: Session) -> dict[str, Any]:
    """Compare Agora with the chat and feed engines and queue fixes (see service.py)."""
    return service.run_nightly(db)


PERIODIC_JOBS = [("reconcile.nightly", service.run_nightly, DAY)]
