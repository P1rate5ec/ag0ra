"""Periodic job worker: `python -m agora.worker` (add `--once` to run one pass).

Job filter (split workers): `--only` / `--exclude` take job patterns (`payments.*`, `payments`, an exact name, or a
group such as `@payments`, see `jobs.JOB_GROUPS`), comma separated or repeated. Defaults come from AGORA_WORKER_JOBS
(only) and AGORA_WORKER_EXCLUDE. A filter that matches no job refuses to start. The production start check ignores
fake providers of features whose jobs this worker does not run (`start_problems`), so a split worker needs only
its own credentials.

Every job runs in its own session and transaction. A failing job is logged and recorded; it never stops the
others. A row per job in `core_job_runs` is the lock: a worker claims a due job with one conditional UPDATE
(`locked_until < now`), so two workers never run the same job at once, and a crashed worker's lock expires.
"""
from __future__ import annotations

import argparse
import logging
import os
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core.db import session_factory
from agora.core.ids import utcnow
from agora.core.models import JobRun

log = logging.getLogger("agora.worker")
LOCK_SECONDS = 15 * 60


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


def _finish(name: str, status: str, error: str, now: datetime) -> None:
    db = session_factory()()
    try:
        row = db.get(JobRun, name)
        if row is not None:
            row.locked_by, row.locked_until = None, None
            row.last_status, row.last_error, row.last_finished_at = status, error[:500], now
            row.runs = (row.runs or 0) + 1
            db.commit()
    finally:
        db.close()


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


def run_pass(now: datetime | None = None, worker_id: str | None = None, jobs=None,
             selection: Selection | None = None) -> dict[str, str]:
    """Run every due job once (only the selected ones). Returns {job_name: "ok" | "error" | "skipped" | "missing"}."""
    from agora.jobs import all_jobs

    now = now or utcnow()
    worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
    out: dict[str, str] = {}
    todo = jobs if jobs is not None else all_jobs()
    if selection is not None:
        todo = selection.apply(todo)
    for job in todo:
        if not job.available:
            out[job.name] = "missing"
            continue
        if not claim(job.name, job.interval, now, worker_id):
            out[job.name] = "skipped"
            continue
        db: Session = session_factory()()
        try:
            result = job.run(db, now)
            db.commit()
            out[job.name] = "ok"
            log.info("job %s ok (%s)", job.name, _brief(result))
            _finish(job.name, "ok", "", now)
        except Exception as exc:
            db.rollback()
            out[job.name] = "error"
            log.exception("job %s failed", job.name)
            _finish(job.name, "error", f"{type(exc).__name__}: {exc}", now)
        finally:
            db.close()
    return out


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
    problems = start_problems(get_settings(), names, only_mode=bool(selection.only))
    if problems:  # same refusal as the API (create_app): never run jobs on fakes or unsafe settings in production
        raise SystemExit("unsafe settings: " + "; ".join(problems))
    init_db()
    log.info("worker runs %d jobs: %s", len(names), ", ".join(names))
    if args.once:
        print(run_pass(selection=selection))
    else:
        run_forever(poll_seconds=args.poll, selection=selection)


if __name__ == "__main__":
    main()
