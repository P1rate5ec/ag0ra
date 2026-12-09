"""Side-effect outbox: network calls (chat engine, feed engine, Keycloak, providers) run AFTER the database commit.

Why: a route that calls the chat engine and then fails (even with a 404) rolls back the database while the engine
keeps the change. Here the route only writes an intent row in its own transaction:

    from agora.core import sideeffects
    sideeffects.enqueue(db, "chat.add_members", {"stream": s, "user_ids": [...]}, key=f"group:{gid}:add:{uid}")

and the handler registered for that kind performs the call later:

    @sideeffects.handler("chat.add_members")
    def _add(db, payload): get_chat_bridge().add_members(...)

Delivery: right after the publisher commits, an after_commit hook runs that transaction's rows in a fresh session
(so the request stays fast when the engine is up). Rows that fail stay `pending` with exponential backoff; the
worker job `core.run_side_effects` retries them until MAX_ATTEMPTS, then marks them `dead` (visible to staff).
A rolled-back transaction leaves no row, so it calls nothing. Delivery is AT LEAST ONCE: handlers must be
idempotent (add-member, block and deactivate calls already are on both engines). `key` dedupes enqueues: a second
enqueue with the same key while the first is not yet done is ignored.

Tests: the after_commit hook runs too, so HTTP tests see the effect once the route commits. Service-level tests
that never commit call `sideeffects.drain(db)` to run pending rows inline.

Isolated kinds (`@handler(kind, isolated=True)`, money side effects): each row runs in its OWN session and
transaction, never inside the worker's batch, and the handler may call `checkpoint(db)` to commit its progress
(e.g. a payout marked `sending` before the provider call), so a crash or a rolled-back batch can never undo what a
provider already did. While it runs the row is leased (`next_attempt_at` pushed LEASE_SECONDS ahead), so other
workers leave it alone after a checkpoint released its row lock. `drain` runs isolated rows inline (checkpoint
only flushes there).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, select, text, update
from sqlalchemy import event as sa_event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from .db import Base, IdMixin, JSONType
from .ids import new_id, utcnow

log = logging.getLogger("agora.sideeffects")
SideEffectHandler = Callable[[Session, dict[str, Any]], Any]

MAX_ATTEMPTS = 10
_PENDING = "agora_sideeffects_pending"
_handlers: dict[str, SideEffectHandler] = {}
_isolated: set[str] = set()
ISOLATED_SESSION = "agora_sideeffects_isolated"
LEASE_SECONDS = 300


class SideEffect(Base, IdMixin):
    __tablename__ = "core_side_effects"

    kind: Mapped[str] = mapped_column(String(100), index=True)
    key: Mapped[str] = mapped_column(String(200), index=True, default="")
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending | done | dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(String(200), default="")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # One PENDING row per non-empty key (review finding 10): the dedupe in `enqueue` is race-safe, not just a SELECT.
    __table_args__ = (Index("uq_core_side_effects_pending_key", "key", unique=True,
                            postgresql_where=text("status = 'pending' AND key <> ''"),
                            sqlite_where=text("status = 'pending' AND key <> ''")),)


def handler(kind: str, *, isolated: bool = False) -> Callable[[SideEffectHandler], SideEffectHandler]:
    def deco(fn: SideEffectHandler) -> SideEffectHandler:
        _handlers[kind] = fn
        (_isolated.add if isolated else _isolated.discard)(kind)
        return fn
    return deco


def checkpoint(db: Session) -> None:
    """Inside an isolated handler: commit the work so far (the row lease stays). Anywhere else: flush."""
    if db.info.get(ISOLATED_SESSION):
        db.commit()
    else:
        db.flush()


def registered_kinds() -> list[str]:
    return sorted(_handlers)


def enqueue(db: Session, kind: str, payload: dict[str, Any] | None = None, *, key: str = "") -> str | None:
    """Record an intent in the caller's transaction. Returns the row id, or None if `key` is already pending.
    A keyed insert runs in a SAVEPOINT: if a concurrent transaction committed the same pending key first, the
    partial unique index `uq_core_side_effects_pending_key` rejects ours and only the savepoint is rolled back."""
    if key:
        dup = db.scalar(select(SideEffect.id).where(SideEffect.key == key, SideEffect.status == "pending"))
        if dup:
            return None
    row = SideEffect(id=new_id(), kind=kind, key=key, payload=dict(payload or {}), status="pending", attempts=0,
                     next_attempt_at=utcnow())
    if key:
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
        except IntegrityError:
            return None  # the same intent is already pending (inserted concurrently)
    else:
        db.add(row)
    db.info.setdefault(_PENDING, []).append(row.id)
    return row.id


def _aware(dt: datetime) -> datetime:
    from datetime import UTC
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


HOLD_SECONDS = 600


class Held(Exception):
    """Raised by a handler that must not run now (its module is `off`): the row is held like an off module's own
    rows (no attempt counted, retried after HOLD_SECONDS), never dead-lettered."""


def _hold(row: SideEffect, now: datetime) -> str:
    row.last_error = "held: module off"
    row.next_attempt_at = now + timedelta(seconds=HOLD_SECONDS)
    return "held"


def _run_one(db: Session, row: SideEffect, now: datetime) -> str:
    fn = _handlers.get(row.kind)
    from . import release

    if fn is not None and not release.callable_running(fn):
        # Third-pass N3 / Kimi Phase 0: an `off` module's outbound calls (an escrow payout, a server order) are HELD,
        # not run and not dead-lettered: no attempt is counted, and they resume if the module is switched back on.
        # money_inventory lists held money rows for manual reconciliation.
        return _hold(row, now)
    if fn is None:
        row.attempts += 1
        row.last_error = "no handler registered"
        row.next_attempt_at = now + timedelta(minutes=5)
        if row.attempts >= MAX_ATTEMPTS:
            row.status = "dead"
        return "missing"
    try:
        with db.begin_nested():
            fn(db, dict(row.payload or {}))
    except Held:
        return _hold(row, now)
    except Exception as exc:  # noqa: BLE001 - recorded and retried, never raised to the caller
        row.attempts += 1
        row.last_error = type(exc).__name__[:200]
        row.next_attempt_at = now + timedelta(seconds=min(3600, 15 * (2 ** row.attempts)))
        if row.attempts >= MAX_ATTEMPTS:
            row.status = "dead"
        log.error("side effect %s failed (%s), attempt %s", row.kind, row.last_error, row.attempts)
        return "dead" if row.status == "dead" else "retry"
    row.status, row.done_at, row.last_error = "done", now, ""
    return "done"


def held_kinds() -> list[str]:
    """Kinds whose handler belongs to an `off` module (release gating): their rows are held, not run."""
    from . import release

    return sorted(k for k, fn in _handlers.items() if not release.callable_running(fn))


def _run_isolated(bind: Any, row_id: str, now: datetime, due: datetime) -> str | None:
    """One isolated row in its own session/transaction (see module docstring). None: taken or not due."""
    with Session(bind=bind) as s:
        q = select(SideEffect).where(SideEffect.id == row_id, SideEffect.status == "pending",
                                     SideEffect.next_attempt_at <= due)
        if s.get_bind().dialect.name == "postgresql":
            q = q.with_for_update(skip_locked=True)
        row = s.scalars(q).first()
        if row is None:
            return None
        fn = _handlers.get(row.kind)
        from . import release

        if fn is None or not release.callable_running(fn):
            res = _run_one(s, row, now)  # held / missing: same bookkeeping as a batch row, nothing runs
            s.commit()
            return res
        row.next_attempt_at = now + timedelta(seconds=LEASE_SECONDS)  # the lease; persisted by a checkpoint
        s.info[ISOLATED_SESSION] = True
        try:
            fn(s, dict(row.payload or {}))
            s.flush()
        except Exception as exc:  # noqa: BLE001 - recorded and retried, never raised to the caller
            s.rollback()  # only the work after the last checkpoint is undone
            s.info.pop(_PENDING, None)
            row = s.get(SideEffect, row_id, populate_existing=True)
            if row is None or row.status != "pending":
                return None
            row.attempts += 1
            row.last_error = type(exc).__name__[:200]
            row.next_attempt_at = now + timedelta(seconds=min(3600, 15 * (2 ** row.attempts)))
            if row.attempts >= MAX_ATTEMPTS:
                row.status = "dead"
            log.error("side effect %s failed (%s), attempt %s", row.kind, row.last_error, row.attempts)
            s.commit()
            return "dead" if row.status == "dead" else "retry"
        row.status, row.done_at, row.last_error = "done", now, ""
        s.commit()
        return "done"


def run_pending(db: Session, now: datetime | None = None, limit: int = 200,
                ids: list[str] | None = None, due_before: datetime | None = None,
                isolate: bool = True) -> dict[str, int]:
    """Run due pending rows (worker job; flushes, the caller commits). Rows are locked with SKIP LOCKED on
    Postgres so two workers never run the same row at once.

    Held kinds (an `off` module's handlers) are left out of the batch in SQL and pushed back with one UPDATE that
    does not count toward `limit`, so a backlog of held rows can never fill the batch and starve core retries
    (review finding 3). The batch is ordered by `next_attempt_at` (then age), so a row that just failed waits its
    backoff behind rows that are due longer. Rows of isolated kinds each run in their own
    committed transaction (`isolate=False`: inline in `db`, as `drain` does)."""
    now = now or utcnow()
    out: dict[str, int] = {"done": 0, "retry": 0, "dead": 0, "missing": 0}
    q = select(SideEffect).where(SideEffect.status == "pending")
    if ids is not None:
        q = q.where(SideEffect.id.in_(ids))
    else:
        due = due_before or now
        q = q.where(SideEffect.next_attempt_at <= due)
        held = held_kinds()
        if held:
            q = q.where(SideEffect.kind.not_in(held))
            n = db.execute(update(SideEffect)
                           .where(SideEffect.status == "pending", SideEffect.next_attempt_at <= due,
                                  SideEffect.kind.in_(held))
                           .values(last_error="held: module off", next_attempt_at=now + timedelta(seconds=HOLD_SECONDS))
                           .execution_options(synchronize_session="fetch")).rowcount or 0
            if n:
                out["held"] = int(n)
    q = q.order_by(SideEffect.next_attempt_at, SideEffect.created_at).limit(limit)
    if isolate and _isolated:
        for rid in db.scalars(q.with_only_columns(SideEffect.id).where(SideEffect.kind.in_(sorted(_isolated)))).all():
            res = _run_isolated(db.get_bind(), rid, now, due_before or now)  # a leased row is not due
            if res is not None:
                out[res] = out.get(res, 0) + 1
        q = q.where(SideEffect.kind.not_in(sorted(_isolated)))
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update(skip_locked=True)
    for row in db.scalars(q).all():
        res = _run_one(db, row, now)
        out[res] = out.get(res, 0) + 1
    db.flush()
    return out


def drain(db: Session) -> dict[str, int]:
    """Run every pending row now, in the caller's session (tests and scripts)."""
    db.flush()
    db.info.pop(_PENDING, None)
    return run_pending(db, due_before=utcnow() + timedelta(days=3650), isolate=False)


DEFAULT_RETENTION_DAYS = 30


def retention_days() -> int:
    import os

    try:
        return max(1, int(os.environ.get("AGORA_SIDE_EFFECT_RETENTION_DAYS", "") or DEFAULT_RETENTION_DAYS))
    except ValueError:
        return DEFAULT_RETENTION_DAYS


def purge_done(db: Session, now: datetime | None = None) -> int:
    """Retention (Kimi H1): delete DONE rows finished more than AGORA_SIDE_EFFECT_RETENTION_DAYS (default 30) ago.
    Pending and dead rows are never deleted: they are the only record of work still owed (dead rows wait for
    `replay_dead` or a module's reconcile job). Called by the `events.purge_expired` job."""
    from sqlalchemy import delete

    cutoff = (now or utcnow()) - timedelta(days=retention_days())
    n = db.execute(delete(SideEffect).where(SideEffect.status == "done", SideEffect.done_at.is_not(None),
                                            SideEffect.done_at < cutoff)
                   .execution_options(synchronize_session=False)).rowcount or 0
    db.flush()
    return int(n)


def replay_dead(db: Session, ids: list[str] | None = None) -> int:
    """Operator replay: dead rows (all, or `ids`) go back to pending with a fresh attempt budget, due now."""
    q = select(SideEffect).where(SideEffect.status == "dead")
    if ids is not None:
        q = q.where(SideEffect.id.in_(ids))
    rows = list(db.scalars(q))
    for row in rows:
        row.status, row.attempts, row.last_error, row.next_attempt_at = "pending", 0, "", utcnow()
    db.flush()
    return len(rows)


def dead_letters(db: Session, limit: int = 100) -> list[dict[str, Any]]:
    rows = db.scalars(select(SideEffect).where(SideEffect.status == "dead")
                      .order_by(SideEffect.created_at.desc()).limit(limit)).all()
    return [{"id": r.id, "kind": r.kind, "key": r.key, "attempts": r.attempts, "last_error": r.last_error,
             "created_at": _aware(r.created_at).isoformat()} for r in rows]


def _run_after_commit(session: Session, ids: list[str]) -> None:
    try:
        bind = session.get_bind()
    except Exception:  # noqa: BLE001 - unbound session: the worker runs them later
        return
    with Session(bind=bind) as s:
        try:
            run_pending(s, ids=ids)
            s.commit()
        except Exception as exc:  # noqa: BLE001 - never break the caller after its commit
            s.rollback()
            log.error("side effects after commit failed (%s); the worker will retry", type(exc).__name__)


@sa_event.listens_for(Session, "after_commit")
def _on_commit(session: Session) -> None:
    if session.in_nested_transaction():  # `after_commit` also fires when a SAVEPOINT is released: not a real commit
        return
    ids = session.info.pop(_PENDING, None)
    if ids:
        _run_after_commit(session, ids)


@sa_event.listens_for(Session, "after_soft_rollback")
def _on_rollback(session: Session, previous_transaction: Any) -> None:
    # Outermost rollback only: `after_rollback` also fires for a rolled-back SAVEPOINT (a failed event handler or
    # side-effect handler), which must not drop the transaction's other pending side effects.
    if previous_transaction.parent is None:
        session.info.pop(_PENDING, None)


