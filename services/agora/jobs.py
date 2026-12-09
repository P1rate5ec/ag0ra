"""Registry of periodic jobs.

Two sources, merged (explicit wins on name clashes):
1. `REGISTRY` below: `name -> (import path "module:function", interval seconds)`.
2. Convention, for any module (new modules need no core change): `agora/modules/<m>/api.py` (or `jobs.py`)
   may define `PERIODIC_JOBS = [("<m>.<job>", callable, interval_seconds), ...]`.

A job function takes `db` and optionally `now` (passed when the signature has a `now` parameter). It flushes;
the worker commits. Missing modules or functions are tolerated: the job is reported as "missing".

Long jobs that walk many independent items (one workspace, one row) should commit per item instead of holding
one transaction for the whole run, so one bad item cannot roll back the others' work (or lose a record of a call
to an outside service). Use `each_item(db)` (a savepoint per item, then a commit point) or `commit_point(db)`.
Both commit only inside the worker (which marks its job session); anywhere else (a route, a test) they just flush
and leave the transaction to the caller, so the job signature and every existing caller keep working.
A commit point also renews the job's lock (the worker renews it in the background too).
"""
from __future__ import annotations

import importlib
import inspect
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

log = logging.getLogger("agora.jobs")

MINUTE, HOUR, DAY = 60, 3600, 86400

REGISTRY: dict[str, tuple[str, int]] = {
    "core.run_side_effects": ("agora.core.sideeffects:run_pending", MINUTE),
    "account.retry_provisioning": ("agora.modules.account.service:retry_failed", 15 * MINUTE),
    "matching.weekly_collisions": ("agora.modules.matching.collision:run_weekly_collisions", DAY),  # weekly ISO cap inside
    "requests.due_ratings": ("agora.modules.requests.service:due_ratings", HOUR),
    "notifications.process_outbox": ("agora.modules.notifications.api:process_outbox", MINUTE),
    "bots.run_due_ticks": ("agora.modules.bots.api:run_due_ticks", 5 * MINUTE),
    "paperrooms.schedule_due_sessions": ("agora.modules.paperrooms.scheduler:schedule_due_sessions", 15 * MINUTE),
    "missingpiece.widen_due": ("agora.modules.missingpiece.api:widen_due", HOUR),
    "governance.close_due_votes": ("agora.modules.governance.api:close_due_votes", 5 * MINUTE),
    "payments.run_daily": ("agora.modules.payments.service:run_daily", DAY),
    "workspaces.tick": ("agora.modules.workspaces.api:tick", MINUTE),
    "seal.upgrade_pending_proofs": ("agora.modules.seal.api:upgrade_pending_proofs", HOUR),
    "escrow.tick": ("agora.modules.escrow.api:tick", 5 * MINUTE),
    "raceradar.run_daily": ("agora.modules.raceradar.api:run_daily", DAY),
    "fieldverdict.retire_due": ("agora.modules.fieldverdict.api:retire_due", HOUR),
    "neutralground.expire_due": ("agora.modules.neutralground.api:expire_due", 15 * MINUTE),
    "manyhands.release_due": ("agora.modules.manyhands.api:release_due", 15 * MINUTE),
    "favorloops.find_loops": ("agora.modules.favorloops.api:find_loops", DAY),
    "coldread.maintenance": ("agora.modules.coldread.api:maintenance", HOUR),
    "folklore.run_maintenance": ("agora.modules.folklore.api:run_maintenance", DAY),
    "outsideear.purge_expired": ("agora.modules.outsideear.api:purge_expired", DAY),
    "frontdesk.send_due_digests": ("agora.modules.frontdesk.queue:send_due_digests", HOUR),
    "publishing.send_reminders": ("agora.modules.publishing.review:send_reminders", DAY),
    "ifwevanish.check_heartbeats": ("agora.modules.ifwevanish.api:check_heartbeats", HOUR),
    "anomaly.find_matches": ("agora.modules.anomaly.api:find_matches", DAY),
    "events.relay_outbox": ("agora.core.events:relay_outbox", MINUTE),  # retries Redis delivery
    "events.purge_expired": ("agora.core.events:purge_expired", HOUR),  # event retention
}


JOB_SESSION_KEY = "agora.job_context"


@dataclass
class JobContext:
    """Set on the worker's job session (`db.info[JOB_SESSION_KEY]`)."""

    name: str
    renew: Callable[[], bool] = field(default=lambda: True)
    commits: int = 0


def job_context(db: Any) -> JobContext | None:
    return getattr(db, "info", {}).get(JOB_SESSION_KEY)


def commit_point(db: Any) -> bool:
    """Commit the job's work so far (inside the worker) and renew its lock; elsewhere only flush. Returns True if
    it committed. Never call it inside an open savepoint (`each_item` calls it after the savepoint closed)."""
    ctx = job_context(db)
    if ctx is None:
        db.flush()
        return False
    db.commit()
    ctx.commits += 1
    try:
        ctx.renew()
    except Exception:  # noqa: BLE001 - the background heartbeat keeps trying
        log.warning("lock renewal failed for job %s", ctx.name)
    return True


@contextmanager
def each_item(db: Any, what: str = "item") -> Iterator[None]:
    """One independent unit of a long job: runs in a savepoint (an error, even a database error, rolls back only
    this item and is logged, never raised), then reaches a commit point."""
    try:
        with db.begin_nested():
            yield
    except Exception:
        log.exception("job item failed: %s", what)
    commit_point(db)


@dataclass
class Job:
    name: str
    func: Callable[..., Any] | None
    interval: int
    source: str = "registry"
    missing_reason: str = ""

    @property
    def available(self) -> bool:
        return self.func is not None

    def run(self, db: Any, now: datetime, ctx: JobContext | None = None) -> Any:
        assert self.func is not None
        if ctx is not None:
            db.info[JOB_SESSION_KEY] = ctx
        try:
            params = inspect.signature(self.func).parameters
        except (TypeError, ValueError):
            params = {}
        if "now" in params:
            return self.func(db, now=now)
        return self.func(db)


def _resolve(path: str) -> tuple[Callable[..., Any] | None, str]:
    mod_name, _, attr = path.partition(":")
    try:
        mod = importlib.import_module(mod_name)
    except Exception as exc:  # noqa: BLE001 - a missing or broken module must not stop the other jobs
        return None, f"import failed: {type(exc).__name__}: {str(exc)[:150]}"
    fn = getattr(mod, attr, None)
    return (fn, "") if callable(fn) else (None, f"{attr} not found in {mod_name}")


def _discovered() -> list[Job]:
    from agora.main import discover_modules

    out: list[Job] = []
    for m in discover_modules():
        for sub in ("api", "jobs"):
            try:
                mod = importlib.import_module(f"agora.modules.{m}.{sub}")
            except Exception:  # noqa: BLE001, S112 - load_modules already logs broken modules
                continue
            for entry in getattr(mod, "PERIODIC_JOBS", None) or []:
                try:
                    name, fn, interval = entry
                    out.append(Job(str(name), fn, int(interval), source=f"{m}.{sub}"))
                except (TypeError, ValueError):
                    log.warning("bad PERIODIC_JOBS entry in %s.%s", m, sub)
    return out


def all_jobs() -> list[Job]:
    jobs: dict[str, Job] = {j.name: j for j in _discovered()}
    for name, (path, interval) in REGISTRY.items():
        fn, why = _resolve(path)
        jobs[name] = Job(name, fn, interval, source="registry", missing_reason=why)
    return sorted(jobs.values(), key=lambda j: j.name)


# ---- selection (split workers) ----------------------------------------------------------------------------------
# Job groups for the split workers in infra/docker-compose.yml (profile split-workers); see docs/security/CREDENTIALS.md.
JOB_GROUPS: dict[str, tuple[str, ...]] = {
    "payments": ("payments.*", "escrow.*", "fieldverdict.*"),
    "workspace": ("workspaces.*",),
    "exec": ("neutralground.*",),
}
# Which jobs a fake-provider feature key (core.config.FAKE_KEYS) matters for. A worker that runs none of a feature's
# jobs does not need that feature's credentials, so its start check ignores that feature (see worker.start_problems).
FEATURE_JOBS: dict[str, tuple[str, ...]] = {
    "escrow_card": ("escrow.",), "escrow_chain": ("escrow.",),
    "payments_card": ("payments.",), "payments_crypto": ("payments.",),
    "neutralground": ("neutralground.",), "travelinganalysis": ("neutralground.",), "score": ("neutralground.",),
    "workspace_storage": ("workspaces.",), "workspace_mesh": ("workspaces.",),
    # Deposits happen in API routes; no job (publishing.send_reminders only notifies) needs these credentials.
    "publishing_zenodo": (), "publishing_doi": (), "publishing_orcid": (),
}


def parse_patterns(values: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Comma/space separated job patterns; `@payments` expands to a JOB_GROUPS entry. Unknown groups raise."""
    if not values:
        return []
    items = [values] if isinstance(values, str) else list(values)
    out: list[str] = []
    for item in items:
        for raw in item.replace(",", " ").split():
            if raw.startswith("@"):
                if raw[1:] not in JOB_GROUPS:
                    raise ValueError(f"unknown job group {raw!r}; known: {', '.join('@' + g for g in JOB_GROUPS)}")
                out.extend(JOB_GROUPS[raw[1:]])
            else:
                out.append(raw)
    return out


def matches(name: str, pattern: str) -> bool:
    """`payments.*` (glob), `payments` (= `payments.*`) or an exact job name."""
    import fnmatch

    if not any(c in pattern for c in "*?[") and "." not in pattern:
        pattern += ".*"
    return fnmatch.fnmatchcase(name, pattern)


def select_jobs(jobs: list[Job], only: list[str] | None = None, exclude: list[str] | None = None) -> list[Job]:
    """Jobs matching any `only` pattern (all when empty) and no `exclude` pattern."""
    return [j for j in jobs
            if (not only or any(matches(j.name, p) for p in only)) and not any(matches(j.name, p) for p in exclude or [])]
