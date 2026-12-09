"""Periodic job worker: `python -m agora.worker` (add `--once` to run one pass).

Job filter (split workers): `--only` / `--exclude` take job patterns (`payments.*`, `payments`, an exact name, or a
group such as `@payments`, see `jobs.JOB_GROUPS`), comma separated or repeated. Defaults come from AGORA_WORKER_JOBS
(only) and AGORA_WORKER_EXCLUDE. A filter that matches no job refuses to start. The production start check ignores
fake providers of features whose jobs this worker does not run (`start_problems`), so a split worker needs only
its own credentials.

Every job runs in its own session. A failing job is logged and recorded; it never stops the others. A row per job
in `core_job_runs` is the lock: a worker claims a due job with one conditional UPDATE (`locked_until < now`), so two
workers never run the same job at once, and a crashed worker's lock expires after LOCK_SECONDS. While a job runs, a
heartbeat thread extends its lock every HEARTBEAT_SECONDS (and every `jobs.commit_point` renews it too), so a long
job never loses its lock to a second worker; the lock is released when the job ends. Each claim gets its own owner
token (`new_owner`: worker id + run id, a fencing token). Before the job's final commit the worker re-checks, in the
job's transaction and under a row lock, that the token still owns the lock, and `_finish` is a conditional UPDATE on
the token: a stale run (lease expired, job re-claimed) can neither commit its last transaction, release the new
lock nor overwrite the new run's status (Kimi H2). Per-item `commit_point` commits are guarded by the heartbeat
only, so jobs must stay idempotent.

Jobs run concurrently on a small thread pool (AGORA_WORKER_THREADS, default 4), each with its own sessions, so one
slow job does not starve the others. On an in-memory SQLite database (tests) the pool defaults to one thread, since
that engine shares a single connection. Long jobs commit per item with `jobs.each_item` / `jobs.commit_point`
(the job session is marked so those helpers commit only inside the worker).
"""
from __future__ import annotations

import argparse
import logging
import os
import socket
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Self

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core.db import session_factory
from agora.core.ids import new_id, utcnow
from agora.core.models import JobRun

log = logging.getLogger("agora.worker")
LOCK_SECONDS = 5 * 60  # lease; renewed by the heartbeat while the job runs
HEARTBEAT_SECONDS = 60.0
DEFAULT_THREADS = 4
stale_finishes: Counter[str] = Counter()  # job name -> stale finishes / commits rejected since start


def _aware(dt: datetime | None) -> datetime | None:

    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def _ensure_row(name: str) -> None:
    db = session_factory()()
    try:
        if db.get(JobRun, name) is None:
            db.add(JobRun(name=name))
            db.commit()
    except IntegrityError:
        db.rollback()  # another worker created it
    finally:
        db.close()


def claim(name: str, interval: int, now: datetime, worker_id: str) -> bool:
    """Atomically claim `name` if it is due (never run, or last start older than `interval`) and not locked."""
    _ensure_row(name)
    db = session_factory()()
    try:
        due_before = now - timedelta(seconds=interval)
        res = db.execute(
            update(JobRun)
            .where(JobRun.name == name,
                   or_(JobRun.locked_until.is_(None), JobRun.locked_until < now),
                   or_(JobRun.last_started_at.is_(None), JobRun.last_started_at <= due_before))
            .values(locked_by=worker_id, locked_until=now + timedelta(seconds=LOCK_SECONDS), last_started_at=now)
        )
        db.commit()
        return res.rowcount == 1
    finally:
        db.close()


def renew(name: str, worker_id: str, now: datetime) -> bool:
    """Extend `worker_id`'s lock on `name` to now + LOCK_SECONDS. False if the lock is no longer ours."""
    db = session_factory()()
    try:
        res = db.execute(update(JobRun).where(JobRun.name == name, JobRun.locked_by == worker_id,
                                              JobRun.locked_until.is_not(None))
                         .values(locked_until=now + timedelta(seconds=LOCK_SECONDS)))
        db.commit()
        return res.rowcount == 1
    finally:
        db.close()


class Heartbeat:
    """Background thread that renews a job's lock every HEARTBEAT_SECONDS until stopped. Times follow the job's
    clock (`now` at the job's real start, see `run_pass`, plus the real time elapsed since), so a fake clock in tests
    stays consistent and a renewal is never dated before the moment it happens."""

    def __init__(self, name: str, worker_id: str, now: datetime, interval: float | None = None):
        self.name, self.worker_id, self.start_now = name, worker_id, now
        self.interval = HEARTBEAT_SECONDS if interval is None else interval
        self._t0 = time.monotonic()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=f"agora-lock-{name}", daemon=True)
        self.beats = 0
        self.lost = False

    def clock(self) -> datetime:
        return self.start_now + timedelta(seconds=time.monotonic() - self._t0)

    def renew_now(self) -> bool:
        ok = renew(self.name, self.worker_id, self.clock())
        self.beats += 1
        if not ok and not self.lost:
            self.lost = True
            log.error("job %s lost its lock (another worker may run it now)", self.name)
        return ok

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.renew_now()
            except Exception:  # try again at the next beat; the lease covers several beats
                log.exception("lock heartbeat failed for job %s", self.name)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


def _finish(name: str, status: str, error: str, now: datetime, worker_id: str | None = None) -> bool:
    """Record the run and release the lock: one conditional UPDATE that matches the claim's owner token (Kimi H2),
    so a stale finisher (its lease expired and another worker claimed the job) changes nothing: it neither releases
    the new owner's lock nor overwrites its status. Returns False for a rejected stale finish."""
    db = session_factory()()
    try:
        q = update(JobRun).where(JobRun.name == name)
        if worker_id is not None:
            q = q.where(JobRun.locked_by == worker_id)
        res = db.execute(q.values(locked_by=None, locked_until=None, last_status=status, last_error=error[:500],
                                  last_finished_at=now, runs=func.coalesce(JobRun.runs, 0) + 1))
        db.commit()
        if res.rowcount != 1:
            stale_finishes[name] += 1
            log.error("job %s: stale finish rejected (the lock belongs to another run now)", name)
            return False
        return True
    finally:
        db.close()


def _still_owner(db: Session, name: str, owner: str) -> bool:
    """Fence for the job's own commit: lock our JobRun row in the job's transaction (FOR UPDATE on Postgres, so a
    competing claim waits for this commit) and check the claim is still ours."""
    q = select(JobRun.locked_by).where(JobRun.name == name)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    return db.execute(q).scalar_one_or_none() == owner


def new_owner(worker_id: str) -> str:
    """A per-claim owner token (fencing token): the worker id plus a random run id, unique even when two
    containers share a hostname and pid."""
    return f"{worker_id[:110]}#{new_id()[:16]}"


@dataclass(frozen=True)
class Selection:
    only: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()

    @classmethod
    def build(cls, only: list[str] | None = None, exclude: list[str] | None = None) -> Selection:
        from agora.jobs import parse_patterns

        o = parse_patterns(only) if only else parse_patterns(os.environ.get("AGORA_WORKER_JOBS", ""))
        e = parse_patterns(exclude) if exclude else parse_patterns(os.environ.get("AGORA_WORKER_EXCLUDE", ""))
        return cls(tuple(o), tuple(e))

    def apply(self, jobs: list) -> list:
        from agora.jobs import select_jobs

        return select_jobs(jobs, list(self.only), list(self.exclude))


def _thread_count(explicit: int | None) -> int:
    if explicit is not None:
        return max(1, explicit)
    try:
        n = int(os.environ.get("AGORA_WORKER_THREADS", "") or DEFAULT_THREADS)
    except ValueError:
        n = DEFAULT_THREADS
    from sqlalchemy.pool import StaticPool

    bind = session_factory().kw.get("bind")
    if bind is not None and isinstance(getattr(bind, "pool", None), StaticPool):
        return 1  # in-memory SQLite: one shared connection, not safe across threads
    return max(1, n)


def run_job(job, now: datetime, worker_id: str) -> str:
    """Claim and run one job in its own session with a lock heartbeat. Returns "ok" | "error" | "skipped".
    `now` must be the job's own start time (not the pass's): the lease runs from it."""
    owner = new_owner(worker_id)
    if not claim(job.name, job.interval, now, owner):
        return "skipped"
    from agora.jobs import JobContext

    with Heartbeat(job.name, owner, now) as hb:
        db: Session = session_factory()()
        try:
            result = job.run(db, now, JobContext(job.name, renew=hb.renew_now))
            if not _still_owner(db, job.name, owner):  # lease lost: never commit over the new owner's run
                db.rollback()
                stale_finishes[job.name] += 1
                log.error("job %s lost its lock before commit; its last transaction was rolled back", job.name)
                return "error"
            db.commit()
            log.info("job %s ok (%s)", job.name, _brief(result))
            status, error = "ok", ""
        except Exception as exc:
            db.rollback()
            log.exception("job %s failed", job.name)
            status, error = "error", f"{type(exc).__name__}: {exc}"
        finally:
            db.close()
    _finish(job.name, status, error, hb.clock(), owner)
    return status


def run_pass(now: datetime | None = None, worker_id: str | None = None, jobs=None,
             selection: Selection | None = None, threads: int | None = None) -> dict[str, str]:
    """Run every due job once (only the selected ones), up to `threads` at a time (default AGORA_WORKER_THREADS).
    Returns {job_name: "ok" | "error" | "skipped" | "missing" | "disabled"} in job order."""
    from agora.jobs import all_jobs

    now = now or utcnow()
    t0 = time.monotonic()
    worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
    todo = jobs if jobs is not None else all_jobs()
    if selection is not None:
        todo = selection.apply(todo)
    from agora.core import release

    out: dict[str, str] = {j.name: "missing" for j in todo if not j.available}
    # Third-pass N3: jobs of `off` modules are not claimed or run (status "disabled").
    out.update({j.name: "disabled" for j in todo if j.available and not release.job_allowed(j)})
    runnable = [j for j in todo if j.available and j.name not in out]
    n = min(_thread_count(threads), max(1, len(runnable)))

    def safe(job) -> str:
        # The job's real start: the pass's clock plus the time it waited in the pool behind other jobs. Claiming
        # with the pass's start would give a job queued longer than LOCK_SECONDS an already expired lease, and a
        # second worker could run it at the same time (review: probe_lease).
        job_now = now + timedelta(seconds=time.monotonic() - t0)
        try:
            return run_job(job, job_now, worker_id)
        except Exception:  # claim/finish failed (database down): report, never stop the pass
            log.exception("job %s could not be run", job.name)
            return "error"

    if n == 1:
        for job in runnable:
            out[job.name] = safe(job)
    else:
        with ThreadPoolExecutor(max_workers=n, thread_name_prefix="agora-job") as pool:
            for job, status in zip(runnable, pool.map(safe, runnable), strict=True):
                out[job.name] = status
    return {j.name: out[j.name] for j in todo}


def _brief(result: object) -> str:
    if isinstance(result, (list, tuple, set)):
        return f"{len(result)} items"
    return str(result)[:80]


def run_forever(sleep: Callable[[float], None] = time.sleep, clock: Callable[[], datetime] = utcnow,
                poll_seconds: float = 30.0, max_passes: int | None = None, selection: Selection | None = None) -> None:
    passes = 0
    while max_passes is None or passes < max_passes:
        try:
            run_pass(clock(), selection=selection)
        except Exception:
            log.exception("worker pass failed")
        passes += 1
        sleep(poll_seconds)


def start_problems(settings, job_names: list[str], only_mode: bool) -> list[str]:
    """`settings.problems()` for this worker: a fake provider is ignored when the worker runs none of that feature's
    jobs (`jobs.FEATURE_JOBS`); in `--only` mode, features with no mapped jobs (LLM, chat, ...) are ignored too."""
    from agora.core.config import FAKE_KEYS
    from agora.jobs import FEATURE_JOBS

    def relevant(key: str) -> bool:
        prefixes = FEATURE_JOBS.get(key)
        if prefixes is None:
            return not only_mode
        return any(n.startswith(p) for n in job_names for p in prefixes)

    ignored = [k for k in FAKE_KEYS if not relevant(k)]
    if not ignored:
        return settings.problems()
    allowed = [k.strip() for k in settings.allow_fake_providers.split(",") if k.strip()]
    adjusted = settings.model_copy(update={"allow_fake_providers": ",".join(dict.fromkeys([*allowed, *ignored]))})
    return adjusted.problems()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Agora periodic job worker")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll", type=float, default=30.0)
    parser.add_argument("--only", action="append", default=[],
                        help="run only jobs matching these patterns (payments.*, @payments, ...); env AGORA_WORKER_JOBS")
    parser.add_argument("--exclude", action="append", default=[],
                        help="never run jobs matching these patterns; env AGORA_WORKER_EXCLUDE")
    parser.add_argument("--list", action="store_true", help="print the selected job names and exit")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    from agora.core.config import get_settings
    from agora.core.http import install_log_redaction

    install_log_redaction()  # same redaction as the API: no tokens, emails or ids from job logs
    from agora.core.db import init_db
    from agora.jobs import all_jobs
    from agora.main import load_modules

    try:
        selection = Selection.build(args.only, args.exclude)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    load_modules()
    names = [j.name for j in selection.apply(all_jobs())]
    if not names:
        raise SystemExit(f"no job matches --only {list(selection.only)} / --exclude {list(selection.exclude)}")
    if args.list:
        print("\n".join(names))
        return
    from agora.core import release

    names = [j.name for j in selection.apply(all_jobs()) if release.job_allowed(j)]  # off modules' jobs never run
    problems = start_problems(get_settings(), names, only_mode=bool(selection.only))
    if get_settings().is_production:
        problems += release.problems()
    if problems:  # same refusal as the API (create_app): never run jobs on fakes or unsafe settings in production
        raise SystemExit("unsafe settings: " + "; ".join(problems))
    init_db()
    from agora.main import chat_safety_gate

    try:
        chat_safety_gate("worker")  # audit C3: refuses to run in production while the chat realm is open
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc
    log.info("worker runs %d jobs: %s", len(names), ", ".join(names))
    if args.once:
        print(run_pass(selection=selection))
    else:
        run_forever(poll_seconds=args.poll, selection=selection)


if __name__ == "__main__":
    main()
