"""One event stream. Modules publish facts ("request.accepted") and subscribe to others' facts.

In-process handlers run synchronously, in the publisher's transaction, and get the FULL payload
(`{"type": ..., **payload}`). Each handler runs inside its own SAVEPOINT (`db.begin_nested()`): a failing handler
rolls back only its own writes (database errors included, so the publisher's commit still succeeds) and is counted
(`handler_failures`) and logged by name and exception class only (never payload content). Handlers must not call
`db.commit()`/`db.rollback()` themselves, and must not call the network: use `agora.core.sideeffects` for that.

Anything that outlives the request is MINIMIZED first (`minimize`): the `event_log` row and the outbox row keep
only an allow-list of fields. A module declares its event's safe fields with
`register_persisted_fields("<module>.<fact>", ("x_id", ...))`; unregistered events fall back to `_default_keep`:
ids (`*_id`, `*_ids`), `*_at` times, short enum-like `type/kind/status/state/outcome/action/role/source/decision/
visibility` values and plain booleans/integers. Text (content, body, title, message, note, email, name, query, ...)
and nested objects are dropped. Agora must never keep a plaintext copy of chat messages, DMs or notifications.

Retention: `purge_expired` (a worker job) deletes event_log rows and DELIVERED outbox rows (never pending or dead
ones: those wait for delivery or `replay_dead`) older than AGORA_EVENT_RETENTION_DAYS
(default 7; per-type override via `register_persisted_fields(..., retain_days=...)`, None = keep) and trims the
Redis stream by age. The stream is also capped at AGORA_EVENT_STREAM_MAXLEN entries (default 10,000).

Redis delivery is a transactional outbox: when Redis is configured, `publish` adds an `event_outbox` row in the
same transaction. Nothing reaches Redis before commit: an after_commit hook relays that transaction's rows, and the
worker job `events.relay_outbox` retries the rest (attempts counted; `dead` after MAX_ATTEMPTS). A rolled-back
transaction leaves no outbox row, so it sends nothing. Delivery is AT LEAST ONCE: each stream entry carries
`id` (the event_log id, also returned by `publish`); consumers must dedupe on it.
"""
from __future__ import annotations

import json
import logging
import os
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session

from .config import get_settings
from .ids import new_id, utcnow
from .models import EventLog, EventOutbox

log = logging.getLogger("agora.events")
Handler = Callable[[Session, dict[str, Any]], None]

_handlers: dict[str, list[Handler]] = defaultdict(list)
REDIS_STREAM = "agora:events"
MAX_ATTEMPTS = 8
DEFAULT_RETENTION_DAYS = 7
DEFAULT_STREAM_MAXLEN = 10_000
_PENDING = "agora_outbox_pending"
_KEEP = object()  # sentinel: "use the default retention"
handler_failures: Counter[str] = Counter()  # "<event type>:<handler name>" -> failures since start


def subscribe(event_type: str) -> Callable[[Handler], Handler]:
    """Decorator: `@subscribe("request.accepted") def on_accept(db, payload): ...`.

    Put handlers in `agora/modules/<name>/handlers.py`; the app imports that file at startup.
    """

    def deco(fn: Handler) -> Handler:
        if fn not in _handlers[event_type]:
            _handlers[event_type].append(fn)
        return fn

    return deco


def handlers_for(event_type: str) -> list[Handler]:
    return list(_handlers.get(event_type, []))


# ---- minimization -------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class _Spec:
    fields: tuple[str, ...] | None  # None = default rule
    retain_days: Any = _KEEP  # int days, None = never purge, _KEEP = default retention


_specs: dict[str, _Spec] = {}
SAFE_ENUM_KEYS = frozenset({"type", "kind", "status", "state", "outcome", "action", "role", "source", "decision",
                            "visibility"})
DENIED_KEYS = frozenset({"content", "body", "text", "title", "message", "note", "notes", "email", "name", "query",
                         "summary", "description", "abstract", "reason", "comment", "bio", "url", "data", "payload"})


def register_persisted_fields(event_type: str, fields: Iterable[str] | None, *, retain_days: Any = _KEEP) -> None:
    """Declare which payload keys of `event_type` may be stored and sent to Redis (an empty tuple = none; None =
    the default rule). Values are kept as given, so list only ids, enums, numbers and times, never user text.
    `retain_days`: override the retention for this type (None = never purge)."""
    _specs[event_type] = _Spec(tuple(fields) if fields is not None else None, retain_days)


def _scalar(v: Any, max_len: int) -> Any:
    if v is None or isinstance(v, bool | int):
        return v
    if isinstance(v, str) and len(v) <= max_len:
        return v
    return _DROP


_DROP = object()


def _default_keep(key: str, value: Any) -> Any:
    """The value to persist for `key`, or _DROP."""
    k = key.lower()
    if k in DENIED_KEYS:
        return _DROP
    if k.endswith("_ids"):
        if isinstance(value, list | tuple | set):
            vals = [_scalar(x, 128) for x in list(value)[:200]]
            return [x for x in vals if x is not _DROP]
        return _DROP
    if k.endswith("_id"):
        return _scalar(value, 128)
    if k.endswith("_at"):
        return value.isoformat() if isinstance(value, datetime) else _scalar(value, 40)
    if k in SAFE_ENUM_KEYS:
        return _scalar(value, 64)
    if isinstance(value, bool | int) and not isinstance(value, float):
        return value
    return _DROP


def minimize(event_type: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    """The persisted/Redis form of an event payload (see module docstring)."""
    payload = payload or {}
    spec = _specs.get(event_type)
    if spec is not None and spec.fields is not None:
        out = {k: payload[k] for k in spec.fields if k in payload}
        return json.loads(json.dumps(out, default=str))
    kept: dict[str, Any] = {}
    for k, v in payload.items():
        val = _default_keep(str(k), v)
        if val is not _DROP:
            kept[str(k)] = val
    return kept


# Core events (others are registered by the modules that publish them).
register_persisted_fields("chat.message", ("message_id", "group_id", "source"))  # never text, DM peers or is_dm
register_persisted_fields("feed.status", ("event", "status_id", "visibility", "created_at"))
register_persisted_fields("notify", ("user_id", "kind"))  # never title, body or data
register_persisted_fields("group.created", ("group_id", "kind"), retain_days=None)  # makingof milestones
# The only proof that an account's age flags came from the birth-date check (migration c4e8a1f2b9d3 reads it): kept
# for good, so a later data fix never has to treat an older check as unproven (review finding 6).
register_persisted_fields("user.age_checked", ("user_id", "adult"), retain_days=None)


# ---- publish --------------------------------------------------------------------------------------------------
def publish(db: Session, event_type: str, payload: dict[str, Any] | None = None) -> str:
    """Publish an event; returns its id (the idempotency key Redis consumers see as `id`)."""
    payload = payload or {}
    stored = minimize(event_type, payload)
    event_id = new_id()
    db.add(EventLog(id=event_id, type=event_type, payload=stored))
    if redis_enabled():
        row = EventOutbox(id=new_id(), event_id=event_id, type=event_type, payload=stored, status="pending", attempts=0)
        db.add(row)
        db.info.setdefault(_PENDING, []).append(row.id)
    from . import release

    for handler in list(_handlers.get(event_type, [])) + list(_handlers.get("*", [])):
        if not release.handler_allowed(event_type, handler):  # third-pass N3: an `off` module hears nothing
            continue
        try:
            with db.begin_nested():  # audit H1: a failure rolls back this handler's work only
                handler(db, {"type": event_type, **payload})
        except Exception as exc:  # noqa: BLE001 - a broken subscriber must not break the publisher
            name = getattr(handler, "__qualname__", None) or getattr(handler, "__name__", repr(handler))
            handler_failures[f"{event_type}:{name}"] += 1
            log.error("event handler %s failed for %s (%s)", name, event_type, type(exc).__name__)
            if event_type in _durable:
                _queue_handler_retry(db, event_id, event_type, handler, stored)
    return event_id


# ---- durable subscribers (Kimi C6) ------------------------------------------------------------------------------
# For lifecycle events (ban, unban, deactivate, reactivate) a failed subscriber is not only logged: a side-effect
# row re-runs THAT handler later (with the minimized payload: ids and enums only), with backoff, until it succeeds
# or goes dead (visible in the side-effect dead letters). Handlers of durable events must therefore be idempotent
# and state-based (read the current state, never assume the event is the latest). Deletion has its own tracked
# erasure (account/erasure.py), which runs `user.deleted` handlers step by step.
RETRY_KIND = "events.retry_handler"
_durable: set[str] = {"user.banned", "user.unbanned", "user.deactivated", "user.reactivated"}


def register_durable(event_type: str) -> None:
    """Retry failed in-process subscribers of `event_type` through the side-effect outbox."""
    _durable.add(event_type)


def handler_name(fn: Handler) -> str:
    return f"{getattr(fn, '__module__', '?')}:{getattr(fn, '__qualname__', repr(fn))}"[:190]


def _queue_handler_retry(db: Session, event_id: str, event_type: str, fn: Handler, stored: dict[str, Any]) -> None:
    from . import sideeffects

    name = handler_name(fn)
    sideeffects.enqueue(db, RETRY_KIND, {"event_id": event_id, "event_type": event_type, "handler": name,
                                         "payload": stored}, key=f"{RETRY_KIND}:{event_id}:{name}")


def retry_handler(db: Session, data: dict[str, Any]) -> str:
    """Side-effect body: run one subscriber again. Raises when it fails again (the outbox retries it)."""
    event_type, wanted = str(data["event_type"]), str(data["handler"])
    for fn in list(_handlers.get(event_type, [])) + list(_handlers.get("*", [])):
        if handler_name(fn) == wanted:
            from . import release, sideeffects

            if not release.handler_allowed(event_type, fn):  # review finding 9: an `off` module hears nothing,
                raise sideeffects.Held("module off")  # also on retry; held (not dropped) until it is back on
            fn(db, {"type": event_type, **dict(data.get("payload") or {})})
            return "done"
    log.warning("retry of %s for %s skipped: handler no longer registered", wanted, event_type)
    return "skipped"


# ---- Redis + outbox relay ---------------------------------------------------------------------------------------
_redis: Any = None
_redis_override: Any = None


def set_redis(client: Any) -> None:
    """Use `client` (anything with xadd/xtrim) instead of AGORA_REDIS_URL (tests); None restores the default."""
    global _redis_override
    _redis_override = client


def redis_enabled() -> bool:
    return _redis_override is not None or bool(get_settings().redis_url)


def _client() -> Any:
    global _redis
    if _redis_override is not None:
        return _redis_override
    url = get_settings().redis_url
    if not url:
        return None
    if _redis is None:
        import redis

        _redis = redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2)
    return _redis


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def retention_days() -> int:
    return _env_int("AGORA_EVENT_RETENTION_DAYS", DEFAULT_RETENTION_DAYS)


def stream_maxlen() -> int:
    return _env_int("AGORA_EVENT_STREAM_MAXLEN", DEFAULT_STREAM_MAXLEN) or DEFAULT_STREAM_MAXLEN


def relay_outbox(db: Session, now: datetime | None = None, limit: int = 500,
                 ids: Iterable[str] | None = None) -> dict[str, int]:
    """Send pending outbox rows to the Redis stream (worker job; flushes, the caller commits)."""
    out = {"delivered": 0, "failed": 0, "dead": 0}
    client = _client()
    if client is None:
        return out
    now = now or utcnow()
    q = select(EventOutbox).where(EventOutbox.status == "pending")
    if ids is not None:
        q = q.where(EventOutbox.id.in_(list(ids)))
    q = q.order_by(EventOutbox.created_at).limit(limit).with_for_update(skip_locked=True)
    for row in db.execute(q).scalars():
        row.attempts = (row.attempts or 0) + 1
        try:
            client.xadd(REDIS_STREAM, {"id": row.event_id, "type": row.type,
                                       "payload": json.dumps(row.payload or {}, default=str)},
                        maxlen=stream_maxlen(), approximate=True)
        except Exception as exc:  # noqa: BLE001 - Redis down: retry later
            row.last_error = type(exc).__name__[:200]
            out["failed"] += 1
            if row.attempts >= MAX_ATTEMPTS:
                row.status = "dead"
                out["dead"] += 1
                log.error("event %s (%s) dead-lettered after %d attempts", row.event_id, row.type, row.attempts)
            continue
        row.status, row.delivered_at, row.last_error = "delivered", now, ""
        out["delivered"] += 1
    db.flush()
    return out


def _relay_after_commit(session: Session, ids: list[str]) -> None:
    try:
        bind = session.get_bind()
    except Exception:  # noqa: BLE001 - unbound session: the worker relays later
        return
    with Session(bind=bind) as s:
        try:
            relay_outbox(s, ids=ids)
            s.commit()
        except Exception as exc:  # noqa: BLE001 - never break the caller after its commit
            s.rollback()
            log.error("outbox relay after commit failed (%s); the worker will retry", type(exc).__name__)


@sa_event.listens_for(Session, "after_commit")
def _on_commit(session: Session) -> None:
    if session.in_nested_transaction():  # `after_commit` also fires when a SAVEPOINT is released: not a real commit
        return
    ids = session.info.pop(_PENDING, None)
    if ids:
        _relay_after_commit(session, ids)


@sa_event.listens_for(Session, "after_soft_rollback")
def _on_rollback(session: Session, previous_transaction: Any) -> None:
    # Only the outermost rollback discards the pending ids: `after_rollback` also fires for a rolled-back SAVEPOINT
    # (a failed handler), which must not drop the rest of the transaction's outbox rows.
    if previous_transaction.parent is None:
        session.info.pop(_PENDING, None)


# ---- retention ------------------------------------------------------------------------------------------------
def purge_expired(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Delete persisted events older than their retention, and trim the Redis stream by age (worker job)."""
    now = now or utcnow()
    days = retention_days()
    cutoff = now - timedelta(days=days)
    special = {t: s.retain_days for t, s in _specs.items() if s.retain_days is not _KEEP}
    n = db.execute(delete(EventLog).where(EventLog.created_at < cutoff, EventLog.type.not_in(list(special)))
                   .execution_options(synchronize_session=False)).rowcount or 0
    for etype, keep in special.items():
        if keep is None:
            continue
        n += db.execute(delete(EventLog).where(EventLog.type == etype,
                                               EventLog.created_at < now - timedelta(days=int(keep)))
                        .execution_options(synchronize_session=False)).rowcount or 0
    # Kimi H1: only DELIVERED outbox rows expire. Pending and dead rows are the recovery record of an undelivered
    # event; they stay until delivered or replayed (`replay_dead`), whatever their age.
    m = db.execute(delete(EventOutbox).where(EventOutbox.status == "delivered", EventOutbox.created_at < cutoff)
                   .execution_options(synchronize_session=False)).rowcount or 0
    from . import sideeffects

    se = sideeffects.purge_done(db, now)  # same retention rule for the side-effect outbox: done rows only
    db.flush()
    trimmed = 0
    client = _client()
    if client is not None:
        try:
            trimmed = int(client.xtrim(REDIS_STREAM, minid=f"{int(cutoff.timestamp() * 1000)}-0", approximate=True) or 0)
        except Exception as exc:  # noqa: BLE001
            log.error("could not trim the event stream (%s)", type(exc).__name__)
    return {"event_log": n, "outbox": m, "stream": trimmed, "side_effects": se}


def replay_dead(db: Session, ids: Iterable[str] | None = None) -> int:
    """Operator replay: put dead outbox rows (all, or `ids`) back to pending with a fresh attempt budget."""
    q = select(EventOutbox).where(EventOutbox.status == "dead")
    if ids is not None:
        q = q.where(EventOutbox.id.in_(list(ids)))
    rows = list(db.execute(q).scalars())
    for row in rows:
        row.status, row.attempts, row.last_error = "pending", 0, ""
    db.flush()
    return len(rows)


def outbox_stats(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """Counts by status and the age in seconds of the oldest pending and dead rows (for metrics and alerts)."""
    from sqlalchemy import func

    now = now or utcnow()
    out: dict[str, Any] = {"counts": {}, "oldest_pending_s": None, "oldest_dead_s": None}
    for status, count, oldest in db.execute(select(EventOutbox.status, func.count(), func.min(EventOutbox.created_at))
                                            .group_by(EventOutbox.status)):
        out["counts"][status] = int(count)
        if status in ("pending", "dead") and oldest is not None:
            oldest = oldest if oldest.tzinfo else oldest.replace(tzinfo=now.tzinfo)
            out[f"oldest_{status}_s"] = max(0, int((now - oldest).total_seconds()))
    return out


def _register_retry_kind() -> None:
    from . import sideeffects

    sideeffects.handler(RETRY_KIND)(retry_handler)


_register_retry_kind()
