"""Periodic jobs (listed in api.PERIODIC_JOBS): send the single confirmation e-mail, recover the claims of a worker
that stopped, delete expired sign-ups.

A sign-up's way through `send_due_confirmations` (status column):
  pending --claim (committed)--> claimed --hand-off (compare-and-set, committed)--> handed_off --DATA--> pending
                                                                                                       (+ sent_at)
`claimed` means "a worker is about to send; nothing has reached the relay". `handed_off` means "the content is being
or was transmitted; the relay may have it". The hand-off is committed BEFORE the DATA command and only succeeds while
the row is still this worker's claim (same token hash), so at most one worker can ever pass it for a claim.

Outcomes:
- relay failure before the hand-off (connect, TLS, login, sender refused, a 4xx): the claim is released (the row is
  pending again, no token) and the batch stops; the next try waits 1, 2, 4 ... 60 minutes (`send_backoff`).
- permanent refusal (5xx for the recipient or the message): the sign-up is deleted (`send_refused`).
- failure while or after the content was transmitted: the message may be in the inbox, so it is never sent again;
  the sign-up is deleted (`send_failed`) and the person may simply join again. Deleting rather than keeping it means
  a re-join works at once instead of being a silent no-op for the whole confirmation window.
- a worker that stopped: a `claimed` row older than AGORA_WAITLIST_CLAIM_STALE_MINUTES is re-queued (provably
  nothing was handed over); a `handed_off` one is treated as possibly sent and deleted (`send_failed`).
"""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from agora.core.ids import utcnow
from agora.jobs import commit_point

from . import mailer
from .config import WaitlistSettings, mail_problems, waitlist_settings
from .models import WaitlistCounter, WaitlistEntry
from .service import _bump, _hash, _mail, aware

log = logging.getLogger("agora.waitlist")
BATCH = 100
BACKOFF_MAX_MINUTES = 60
IN_FLIGHT = ("claimed", "handed_off")


def _counter(db: Session, name: str) -> WaitlistCounter | None:
    return db.scalar(select(WaitlistCounter).where(WaitlistCounter.name == name))


def _set_counter(db: Session, name: str, value: int, now: datetime) -> None:
    if _counter(db, name) is None:
        _bump(db, name)  # creates the row (race-safe); the value is set just below
    db.execute(update(WaitlistCounter).where(WaitlistCounter.name == name)
               .values(value=value, updated_at=now).execution_options(synchronize_session=False))
    db.flush()


def _note_failure(db: Session, name: str, now: datetime) -> None:
    _bump(db, name)
    db.execute(update(WaitlistCounter).where(WaitlistCounter.name == name)
               .values(updated_at=now).execution_options(synchronize_session=False))  # last failure time
    db.flush()


def next_attempt_at(db: Session) -> datetime | None:
    """When sending may be tried again after relay failures (None: no back-off)."""
    row = _counter(db, "send_backoff")
    if row is None or row.value <= 0:
        return None
    minutes = min(2 ** (row.value - 1), BACKOFF_MAX_MINUTES)
    return (aware(row.updated_at) or utcnow()) + timedelta(minutes=minutes)


def recover_stale_claims(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Claims of a worker that stopped: re-queue the ones that provably sent nothing, delete the possibly-sent ones."""
    now = now or utcnow()
    cutoff = now - timedelta(minutes=max(5, waitlist_settings().claim_stale_minutes))
    requeued = db.execute(update(WaitlistEntry).where(
        WaitlistEntry.status == "claimed", WaitlistEntry.confirmation_sent_at < cutoff).values(
        status="pending", confirmation_sent_at=None, confirm_token_hash=None)
        .execution_options(synchronize_session=False)).rowcount or 0
    lost = db.execute(delete(WaitlistEntry).where(
        WaitlistEntry.status == "handed_off", WaitlistEntry.confirmation_sent_at < cutoff)
        .execution_options(synchronize_session=False)).rowcount or 0
    db.flush()
    if lost:
        _bump(db, "send_failed", lost)
    if requeued or lost:
        log.warning("waitlist: recovered stale send claims (requeued=%d, possibly sent and deleted=%d)", requeued, lost)
    return {"requeued": requeued, "lost": lost}


def _release(db: Session, entry_id: str, token_hash: str) -> None:
    db.execute(update(WaitlistEntry).where(
        WaitlistEntry.id == entry_id, WaitlistEntry.confirm_token_hash == token_hash,
        WaitlistEntry.status.in_(IN_FLIGHT)).values(status="pending", confirmation_sent_at=None, confirm_token_hash=None)
        .execution_options(synchronize_session=False))
    db.flush()


def _drop(db: Session, entry_id: str, token_hash: str) -> None:
    db.execute(delete(WaitlistEntry).where(WaitlistEntry.id == entry_id, WaitlistEntry.confirm_token_hash == token_hash,
                                           WaitlistEntry.status.in_(IN_FLIGHT))
               .execution_options(synchronize_session=False))
    db.flush()


def send_due_confirmations(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Every minute: one confirmation per pending sign-up, never a second one (see the module docstring)."""
    now = now or utcnow()
    s = waitlist_settings()
    stats = {"sent": 0, "failed": 0, "refused": 0, "deferred": 0, **recover_stale_claims(db, now)}
    commit_point(db)
    if mail_problems(s):
        log.warning("waitlist: confirmations held: production e-mail settings incomplete (see admin summary)")
        return {**stats, "blocked": 1}
    retry_at = next_attempt_at(db)
    if retry_at is not None and now < retry_at:
        return {**stats, "backing_off": 1}
    ids = list(db.scalars(select(WaitlistEntry.id).where(
        WaitlistEntry.status == "pending", WaitlistEntry.confirmation_sent_at.is_(None),
        WaitlistEntry.expires_at > now).order_by(WaitlistEntry.created_at).limit(BATCH)))
    sender = mailer.get_sender()
    for entry_id in ids:
        outcome = _send_one(db, sender, entry_id, now, s)
        if outcome is None:
            continue
        stats[outcome] += 1
        commit_point(db)
        if outcome == "deferred":
            break  # the relay is not taking mail: stop, and back off before the next try
    return stats


def _send_one(db: Session, sender: mailer.Sender, entry_id: str, now: datetime, s: WaitlistSettings) -> str | None:
    token = secrets.token_urlsafe(32)
    token_hash = _hash(token)
    claimed = db.execute(update(WaitlistEntry).where(
        WaitlistEntry.id == entry_id, WaitlistEntry.status == "pending", WaitlistEntry.confirmation_sent_at.is_(None))
        .values(status="claimed", confirmation_sent_at=now, confirm_token_hash=token_hash)
        .execution_options(synchronize_session=False))
    if not claimed.rowcount:
        return None
    commit_point(db)  # durable claim before any contact with the relay (inside the worker; elsewhere a flush)
    entry = db.get(WaitlistEntry, entry_id)
    if entry is None:
        return None
    db.refresh(entry)
    mail = _mail(entry, token, s)
    handed = False

    def hand_off() -> bool:
        nonlocal handed
        n = db.execute(update(WaitlistEntry).where(
            WaitlistEntry.id == entry_id, WaitlistEntry.status == "claimed", WaitlistEntry.confirm_token_hash == token_hash)
            .values(status="handed_off").execution_options(synchronize_session=False)).rowcount
        commit_point(db)  # committed before DATA: from here on this claim is never re-queued
        handed = bool(n)
        return handed

    try:
        sender.send(mail, hand_off)
    except mailer.Refused as exc:
        log.warning("waitlist confirmation refused by the relay (%s); sign-up deleted", exc)
        _drop(db, entry_id, token_hash)
        _note_failure(db, "send_refused", now)
        return "refused"
    except Exception as exc:  # noqa: BLE001 - classified below; never the address in the log
        if isinstance(exc, mailer.NotSent) or not handed:
            log.warning("waitlist confirmation not sent (%s); will try again later", exc if isinstance(
                exc, mailer.SendError) else type(exc).__name__)
            _release(db, entry_id, token_hash)
            _note_failure(db, "send_deferred", now)
            backoff = _counter(db, "send_backoff")
            _set_counter(db, "send_backoff", (backoff.value if backoff else 0) + 1, now)
            return "deferred"
        log.warning("waitlist confirmation may have been sent (%s); sign-up deleted, never resent", exc if isinstance(
            exc, mailer.SendError) else type(exc).__name__)
        _drop(db, entry_id, token_hash)
        _note_failure(db, "send_failed", now)
        return "failed"
    db.execute(update(WaitlistEntry).where(
        WaitlistEntry.id == entry_id, WaitlistEntry.confirm_token_hash == token_hash,
        WaitlistEntry.status.in_(IN_FLIGHT)).values(status="pending").execution_options(synchronize_session=False))
    db.flush()  # a person who already confirmed (fast click) stays confirmed
    backoff = _counter(db, "send_backoff")
    if backoff is not None and backoff.value:
        _set_counter(db, "send_backoff", 0, now)
    return "sent"


def purge_expired(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Hourly: delete unconfirmed sign-ups whose window ended (the address goes with them); count them."""
    now = now or utcnow()
    n = db.execute(delete(WaitlistEntry).where(WaitlistEntry.status == "pending", WaitlistEntry.expires_at <= now)
                   .execution_options(synchronize_session=False)).rowcount or 0
    db.flush()
    _bump(db, "expired", n)
    return {"expired": n}
