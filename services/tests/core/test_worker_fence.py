"""Kimi H2: per-claim owner tokens; a stale run can neither commit, release the new lock, nor overwrite status."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agora import jobs as jobs_mod
from agora import worker
from agora.core.db import session_factory
from agora.core.models import JobRun

T0 = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def _row(name: str) -> JobRun:
    s = session_factory()()
    try:
        return s.get(JobRun, name)
    finally:
        s.close()


def test_owner_tokens_are_unique_per_claim():
    a, b = worker.new_owner("host:1"), worker.new_owner("host:1")
    assert a != b and a.startswith("host:1#") and len(a) <= 128


def test_stale_finisher_cannot_release_or_overwrite_the_new_run(db):
    a, b = worker.new_owner("w"), worker.new_owner("w")  # same host and pid: only the run id differs
    assert worker.claim("t.f", 60, T0, a)
    late = T0 + timedelta(seconds=worker.LOCK_SECONDS + 1)
    assert worker.claim("t.f", 0, late, b)
    before = worker.stale_finishes["t.f"]
    assert worker._finish("t.f", "error", "stale", late, a) is False
    row = _row("t.f")
    assert row.locked_by == b and row.last_status != "error" and worker.stale_finishes["t.f"] == before + 1
    assert worker._finish("t.f", "ok", "", late, b) is True
    row = _row("t.f")
    assert row.locked_by is None and row.last_status == "ok" and row.runs == 1


def test_a_job_whose_lock_was_taken_does_not_commit(db, monkeypatch):
    monkeypatch.setattr(worker, "_still_owner", lambda db, name, owner: False)
    wrote: list[str] = []

    def job(db):
        db.add(JobRun(name="t.side-write"))
        wrote.append("x")

    assert worker.run_pass(T0, "w1", [jobs_mod.Job("t.stolen", job, 60)]) == {"t.stolen": "error"}
    assert wrote and _row("t.side-write") is None  # the stale run's transaction was rolled back
    assert _row("t.stolen").last_status == "never"  # and it recorded nothing over the (hypothetical) new owner


def test_normal_run_still_commits_and_releases(db):
    assert worker.run_pass(T0, "w1", [jobs_mod.Job("t.fine", lambda db: db.add(JobRun(name="t.made")), 60)]) == {
        "t.fine": "ok"}
    assert _row("t.made") is not None and _row("t.fine").locked_by is None
