"""Postgres races for the kcore lane (Kimi C6, H2): lease theft with a stale finisher, single erasure completion,
and engine-state convergence when ban and unban race their outbox rows."""
from __future__ import annotations

import os
import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from agora import jobs as jobs_mod
from agora import worker
from agora.core import db as core_db
from agora.core import events, sideeffects
from agora.core.ids import utcnow
from agora.core.models import EventLog, JobRun, User
from agora.modules.account import erasure, remote, service

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")
T0 = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _session():
    return core_db.session_factory()()


def test_stale_worker_cannot_commit_or_overwrite_after_lease_theft(db, monkeypatch):
    """Worker A stalls past its lease (no heartbeat), worker B claims the job; A resumes: its transaction is rolled
    back, B's lock and later B's status stay intact."""
    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 3600.0)
    a_in, a_go, b_in, b_go = (threading.Event() for _ in range(4))
    results: dict[str, str] = {}

    def job_a(s):
        s.add(JobRun(name="marker.a"))
        a_in.set()
        a_go.wait(30)

    def job_b(s):
        s.add(JobRun(name="marker.b"))
        b_in.set()
        b_go.wait(30)

    late = T0 + timedelta(seconds=worker.LOCK_SECONDS + 5)
    ta = threading.Thread(target=lambda: results.__setitem__("a", worker.run_job(jobs_mod.Job("t.lease", job_a, 60),
                                                                                 T0, "host:1")))
    ta.start()
    assert a_in.wait(30)
    tb = threading.Thread(target=lambda: results.__setitem__("b", worker.run_job(jobs_mod.Job("t.lease", job_b, 0),
                                                                                 late, "host:1")))
    tb.start()
    assert b_in.wait(30)  # B claimed the expired lease: same host and pid, different run token
    a_go.set()
    ta.join(30)
    assert results["a"] == "error"
    s = _session()
    try:
        row = s.get(JobRun, "t.lease")
        assert row.locked_by and row.locked_by.startswith("host:1#") and row.last_status == "never"
        assert s.get(JobRun, "marker.a") is None  # A's work never committed
    finally:
        s.close()
    b_go.set()
    tb.join(30)
    assert results["b"] == "ok"
    s = _session()
    try:
        row = s.get(JobRun, "t.lease")
        assert row.locked_by is None and row.last_status == "ok" and row.runs == 1
        assert s.get(JobRun, "marker.b") is not None
    finally:
        s.close()


def test_concurrent_erasure_retries_complete_once(db, make_user, chat, social):
    state = {"fail": True}

    def broken(d, p):
        if state["fail"]:
            raise RuntimeError("x")

    broken.__qualname__ = "kcore_pg_broken"
    events.subscribe("user.deleted")(broken)
    try:
        u = make_user()
        er = erasure.start(db, u.id)
        db.commit()
        state["fail"] = False
        barrier, errors = threading.Barrier(4), []

        def run():
            s = _session()
            try:
                barrier.wait()
                erasure.retry(s, s.get(type(er), er.id))
                s.commit()
            except Exception as exc:  # noqa: BLE001
                s.rollback()
                errors.append(exc)
            finally:
                s.close()

        threads = [threading.Thread(target=run) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        s = _session()
        try:
            assert s.get(type(er), er.id).status == "complete"
            n = s.scalar(select(func.count()).select_from(EventLog).where(EventLog.type == "account.erased"))
            assert n == 1, (n, errors)
        finally:
            s.close()
    finally:
        events._handlers["user.deleted"].remove(broken)


def test_ban_unban_race_converges_engines_to_final_status(db, make_user, chat, social):
    u = make_user()
    db.commit()
    s = _session()
    try:
        service.ban(s, u.id, "", None)
        s.commit()  # after-commit runner applies the ban
        service.unban(s, u.id, None)
        s.commit()
    finally:
        s.close()
    # Re-run every row (as a slow worker would, out of order): all apply the CURRENT status (active).
    s = _session()
    try:
        for row in s.scalars(select(sideeffects.SideEffect).where(sideeffects.SideEffect.kind == remote.KIND)):
            row.status, row.next_attempt_at = "pending", utcnow() - timedelta(seconds=1)
        s.commit()
        barrier = threading.Barrier(2)

        def run():
            s2 = _session()
            try:
                barrier.wait()
                sideeffects.run_pending(s2)
                s2.commit()
            finally:
                s2.close()

        ts = [threading.Thread(target=run) for _ in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(60)
        s.rollback()
        s.expire_all()  # read what the workers committed
        assert s.get(User, u.id).status == "active"
        last_chat = [c for c in chat.calls if c[0] in ("deactivate_user", "reactivate_user")][-1]
        assert last_chat[0] == "reactivate_user"
        assert remote.status(s, u.id)["in_sync"] is True
    finally:
        s.close()
