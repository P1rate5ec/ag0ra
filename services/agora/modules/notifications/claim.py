"""Outbox claiming for the push and e-mail outboxes (audit H8): one sender per row, a lease for crashed senders.

A sender takes a row with one conditional UPDATE (`pending` and due, or `sending` with an expired lease) that sets
`status="sending"`, a fresh claim token and `claimed_until = now + LEASE` (`now` read from `pass_clock` per row), and counts the attempt. Only one UPDATE
can win; on Postgres the candidate rows are also read with `FOR UPDATE SKIP LOCKED`, so parallel workers (and the
member's test send overlapping the worker) skip rows another sender holds instead of waiting on them. Inside the
worker the claim is committed before the provider call (`jobs.commit_point`), so a crash after the call leaves the
row `sending` until its lease runs out and a later pass recovers it. The final state is written only while the
claim token still matches (`finish`), so a slow sender whose lease was taken over cannot overwrite the new owner.

A crash after the provider accepted a message but before `finish` means one resend after the lease (delivery is at
least once). Each delivery carries an idempotency key derived from the row id (APNs `apns-collapse-id`, FCM
`collapse_key` and notification tag, Web Push `Topic`, e-mail `Message-ID`), so a resend replaces or collapses into
the first copy on the device or in the mailbox instead of showing twice.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from agora.core.ids import new_id

LEASE = timedelta(minutes=5)


def _due(model: Any, now: datetime) -> Any:
    return or_(and_(model.status == "pending", model.next_attempt_at <= now),
               and_(model.status == "sending", model.claimed_until < now))


def pass_clock(now: datetime) -> Callable[[], datetime]:
    """The clock of one outbox pass: `now` (the pass's start, possibly a fake clock in tests) plus the real time
    elapsed since. Each row is claimed with this clock, so a pass that spent minutes on earlier rows never hands out
    a lease that is already expired by the real clock (review finding 1)."""
    t0 = time.monotonic()
    return lambda: now + timedelta(seconds=time.monotonic() - t0)


def due_ids(db: Session, model: Any, now: datetime, limit: int, *where: Any) -> list[str]:
    """Ids of rows a sender may claim now (oldest due first). Rows locked by another sender are skipped (Postgres)."""
    q = select(model.id).where(_due(model, now), *where).order_by(model.next_attempt_at).limit(limit)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update(skip_locked=True)
    return list(db.scalars(q))


def claim(db: Session, model: Any, row_id: str, now: datetime) -> Any | None:
    """Claim one row; returns it (refreshed, `claimed_by` set) or None if another sender has it or it is not due."""
    token = new_id()
    res = db.execute(update(model).where(model.id == row_id, _due(model, now))
                     .values(status="sending", claimed_by=token, claimed_until=now + LEASE, attempts=model.attempts + 1)
                     .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        return None
    return db.get(model, row_id, populate_existing=True)


def finish(db: Session, model: Any, row: Any, token: str, **values: Any) -> bool:
    """Write the outcome and release the claim, only if `token` still owns the row. False if the claim was lost."""
    res = db.execute(update(model).where(model.id == row.id, model.claimed_by == token)
                     .values(claimed_by=None, claimed_until=None, **values)
                     .execution_options(synchronize_session=False))
    db.refresh(row)
    return res.rowcount == 1


def commit_point(db: Session, durable: bool) -> None:
    """`durable` (the outbox job only): commit inside the worker so claims and results are durable per row.
    Otherwise (a route, the member's test send, a security notice sent from inside another job) only flush, so a
    caller's transaction is never committed early."""
    if not durable or db.in_nested_transaction():
        db.flush()
        return
    from agora.jobs import commit_point as _cp

    _cp(db)
