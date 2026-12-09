"""Worker: lock heartbeat, commit points, the thread pool (audit H3)."""
from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from agora import jobs as jobs_mod
from agora import worker
from agora.core.db import session_factory
from agora.core.models import JobRun

T0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def _row(name: str) -> JobRun:
    s = session_factory()()
    try:
        return s.get(JobRun, name)
    finally:
        s.close()


def test_renew_extends_only_our_lock(db):
    assert worker.claim("t.long", 60, T0, "w1")
    later = T0 + timedelta(seconds=worker.LOCK_SECONDS - 10)
    assert worker.renew("t.long", "w1", later) is True
    # the original lease would have expired here; the renewed one has not
    assert worker.claim("t.long", 0, T0 + timedelta(seconds=worker.LOCK_SECONDS + 1), "w2") is False
    assert worker.renew("t.long", "w2", later) is False  # not w2's lock
    assert worker.claim("t.long", 0, later + timedelta(seconds=worker.LOCK_SECONDS + 1), "w2") is True


def test_heartbeat_renews_while_a_long_job_runs_and_releases_at_end(db, monkeypatch):
    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0.05)
    beats: list[datetime] = []
    real = worker.renew

    def spy(name, wid, now):
        beats.append(now)
        return real(name, wid, now)

    monkeypatch.setattr(worker, "renew", spy)

    def slow(db):
        time.sleep(0.4)  # no database use here: the in-memory SQLite connection is shared with the heartbeat
        return "done"

    assert worker.run_pass(T0, "w1", [jobs_mod.Job("t.slow", slow, 60)]) == {"t.slow": "ok"}
    assert len(beats) >= 3 and beats == sorted(beats) and beats[0] > T0
    row = _row("t.slow")
    assert row.locked_by is None and row.locked_until is None and row.last_status == "ok"


def test_heartbeat_flags_a_lost_lock_and_finish_keeps_the_new_owner(db, monkeypatch):
    assert worker.claim("t.x", 60, T0, "w1")
    hb = worker.Heartbeat("t.x", "w1", T0, interval=3600)
    late = T0 + timedelta(seconds=worker.LOCK_SECONDS + 1)
    assert worker.claim("t.x", 0, late, "w2")  # w1 stalled past its lease
    assert hb.renew_now() is False and hb.lost
    worker._finish("t.x", "ok", "", late, "w1")
    assert _row("t.x").locked_by == "w2"  # w1 did not release w2's lock


def test_commit_point_commits_per_item_and_renews(db, monkeypatch):
    renewed: list[str] = []
    monkeypatch.setattr(worker.Heartbeat, "renew_now", lambda self: renewed.append(self.name) or True)

    def per_item(db):
        for i in range(3):
            with jobs_mod.each_item(db, f"item {i}"):
                db.add(JobRun(name=f"t.item{i}"))
                if i == 1:
                    db.add(JobRun(name="t.item0"))  # duplicate key: a real DB error in item 1 only
        return 3

    assert worker.run_pass(T0, "w1", [jobs_mod.Job("t.items", per_item, 60)]) == {"t.items": "ok"}
    assert _row("t.item0") is not None and _row("t.item1") is None and _row("t.item2") is not None
    assert renewed == ["t.items"] * 3


def test_commit_point_outside_the_worker_only_flushes(db):
    db.add(JobRun(name="t.flush"))
    assert jobs_mod.commit_point(db) is False
    db.rollback()
    assert db.get(JobRun, "t.flush") is None


def test_pool_runs_jobs_concurrently_so_a_slow_job_does_not_starve_others(db, monkeypatch):
    # The in-memory SQLite engine shares one connection, so the lock table is replaced here; the real lock under
    # concurrency is covered on Postgres in tests/pg/test_worker_concurrency.py.
    monkeypatch.setattr(worker, "claim", lambda *a: True)
    monkeypatch.setattr(worker, "_finish", lambda *a: None)
    monkeypatch.setattr(worker, "_still_owner", lambda *a: True)  # claim is stubbed: no lock row to check
    lock = threading.Lock()
    running, peak, finished = [0], [0], []

    def make(name: str, secs: float):
        def job(db):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            time.sleep(secs)
            with lock:
                running[0] -= 1
                finished.append(name)
        return jobs_mod.Job(name, job, 60)

    js = [make("t.slow", 1.0), *(make(f"t.fast{i}", 0.2) for i in range(3))]
    t = time.monotonic()
    out = worker.run_pass(T0, "w1", js, threads=4)
    assert time.monotonic() - t < 1.6
    assert out == {j.name: "ok" for j in js} and list(out) == [j.name for j in js]
    assert peak[0] == 4 and finished[-1] == "t.slow"


def test_thread_count_env_and_sqlite_fallback(monkeypatch):
    monkeypatch.setenv("AGORA_WORKER_THREADS", "8")
    from sqlalchemy.pool import StaticPool

    static = isinstance(session_factory().kw["bind"].pool, StaticPool)
    assert worker._thread_count(None) == (1 if static else 8)  # in-memory SQLite: one shared connection
    assert worker._thread_count(3) == 3
    from sqlalchemy.orm import sessionmaker

    monkeypatch.setattr(worker, "session_factory", lambda: sessionmaker())
    assert worker._thread_count(None) == 8
    monkeypatch.setenv("AGORA_WORKER_THREADS", "x")
    assert worker._thread_count(None) == worker.DEFAULT_THREADS


@pytest.mark.parametrize("bad", ["claim", "_finish"])
def test_lock_table_failure_is_reported_not_raised(db, monkeypatch, bad):
    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(worker, bad, boom)
    assert worker.run_pass(T0, "w1", [jobs_mod.Job("t.ok", lambda db: 1, 60)]) == {"t.ok": "error"}
