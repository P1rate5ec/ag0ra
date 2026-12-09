"""Functions other modules may call, and the module's periodic jobs (see README.md)."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import jobs, staff


def summary(db: Session) -> dict[str, Any]:
    """Waitlist counts (open state, confirmed by field, pending, anonymous removal counts). No address."""
    return staff.summary(db)


PERIODIC_JOBS = [("waitlist.send_confirmations", jobs.send_due_confirmations, 60),
                 ("waitlist.purge_expired", jobs.purge_expired, 3600)]
