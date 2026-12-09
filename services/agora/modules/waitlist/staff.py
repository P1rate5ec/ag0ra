"""Staff views: counts by field, the export of confirmed addresses, and erasure on request (all admin-only)."""
from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import wording
from .addresses import InvalidEmail, normalise_email
from .config import is_open, problems, real_email, waitlist_settings
from .jobs import next_attempt_at
from .models import WaitlistCounter, WaitlistEntry
from .service import _bump, aware, unsubscribe_page_url


def summary(db: Session) -> dict[str, Any]:
    """Counts only: no address, no free text."""
    s = waitlist_settings()
    rows = db.execute(select(WaitlistEntry.status, WaitlistEntry.field, func.count())
                      .group_by(WaitlistEntry.status, WaitlistEntry.field)).all()
    by_field = {k: 0 for k in wording.FIELDS}
    pending = 0
    for status, field, n in rows:
        if status == "confirmed":
            by_field[field] = by_field.get(field, 0) + int(n)
        else:
            pending += int(n)
    rows_by_name = {c.name: c for c in db.scalars(select(WaitlistCounter))}
    counters = {k: c.value for k, c in rows_by_name.items()}
    in_flight = db.scalar(select(func.count()).select_from(WaitlistEntry)
                          .where(WaitlistEntry.status.in_(("claimed", "handed_off")))) or 0
    failures = [aware(rows_by_name[k].updated_at) for k in ("send_deferred", "send_failed", "send_refused")
                if counters.get(k)]
    retry = next_attempt_at(db)
    return {"open": is_open(s), "open_setting": bool(s.open), "problems": problems(s), "email": "real" if real_email(s) else "fake",
            "confirmed": sum(by_field.values()), "confirmed_by_field": by_field, "pending": pending,
            "join_requests": counters.get("join_requests", 0),
            "removed": {k: counters.get(k, 0) for k in ("unsubscribed", "expired", "send_failed", "send_refused", "erased")},
            # Confirmation sending health (counts and times only; no address, no relay reply).
            "sending": {"deferred_total": counters.get("send_deferred", 0),
                        "consecutive_deferrals": counters.get("send_backoff", 0),
                        "maybe_sent_deleted": counters.get("send_failed", 0),
                        "refused_deleted": counters.get("send_refused", 0),
                        "in_flight": int(in_flight),
                        "last_failure_at": max(failures).isoformat() if failures else None,  # type: ignore[type-var]
                        "next_attempt_at": retry.isoformat() if retry else None}}


def export(db: Session) -> list[dict[str, Any]]:
    """Confirmed addresses with their consent record and a working unsubscribe link (for any later mailing)."""
    q = select(WaitlistEntry).where(WaitlistEntry.status == "confirmed").order_by(WaitlistEntry.confirmed_at)
    return [{"email": e.email, "field": e.field, "field_other": e.field_other, "lang": e.lang,
             "consent_version": e.consent_version,
             "consent_text": wording.consent_text(e.consent_version, e.lang, e.consent_sender),
             "consented_at": (aware(e.consented_at) or e.consented_at).isoformat(),
             "confirmed_at": (aware(e.confirmed_at) or e.confirmed_at).isoformat() if e.confirmed_at else None,
             "unsubscribe_url": unsubscribe_page_url(e.id)} for e in db.scalars(q)]


def erase(db: Session, email: str) -> bool:
    """Delete an address on request (a non-member who lost the link). True when something was deleted."""
    try:
        address = normalise_email(email)
    except InvalidEmail:
        return False
    n = db.execute(delete(WaitlistEntry).where(WaitlistEntry.email == address)
                   .execution_options(synchronize_session=False)).rowcount or 0
    db.flush()
    _bump(db, "erased", n)
    return bool(n)
