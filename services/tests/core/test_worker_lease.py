"""Review finding 1: a job queued behind a slow job is claimed with its real start time, not the pass's start
(ported from the reviewer's probe_lease.py)."""
from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from agora import jobs as jobs_mod
from agora import worker
from agora.core.db import session_factory
from agora.core.ids import utcnow
from agora.core.models import JobRun


def _row(name: str) -> JobRun:
    s = session_factory()()
    try:
        return s.get(JobRun, name)
    finally:
        s.close()


def test_job_queued_past_the_lease_still_holds_its_lock(db, monkeypatch):
    monkeypatch.setattr(worker, "LOCK_SECONDS", 1)
    seen: dict = {}

    def slow(db):
        time.sleep(1.5)  # longer than the lease: the next job waits in the queue past LOCK_SECONDS

    def victim(db, now=None):
        seen["now"] = now
        seen["started"] = utcnow()
        # a second worker, at real time, must not be able to take the job that is running right now
        seen["second_worker_claimed"] = worker.claim("t.victim", 0, utcnow(), "other#x")

    start = utcnow()
    out = worker.run_pass(start, "w1", [jobs_mod.Job("t.slow", slow, 0), jobs_mod.Job("t.victim", victim, 0)],
                          threads=1)
    assert out == {"t.slow": "ok", "t.victim": "ok"}
    assert seen["second_worker_claimed"] is False
    # the job is given its real start time, not the pass's
    assert seen["now"] >= start + timedelta(seconds=1.4)
    assert abs((seen["started"] - seen["now"]).total_seconds()) < 0.5
    row = _row("t.victim")
    assert row.locked_by is None and row.last_status == "ok"


def test_fake_clock_is_kept_for_the_first_job(db):
    t0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
    calls: list = []
    worker.run_pass(t0, "w1", [jobs_mod.Job("t.one", lambda db, now=None: calls.append(now), 60)])
    assert t0 <= calls[0] < t0 + timedelta(seconds=2)
