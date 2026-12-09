"""Postgres only: two workers' passes at the same time run each job exactly once, and a workspace server is
rented exactly once even when the tick and the side-effect outbox race for it (audit H3)."""
from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime

import pytest

from agora import jobs as jobs_mod
from agora import worker
from agora.core import sideeffects
from agora.core.db import session_factory

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")

T0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def _race(fn, n: int = 2) -> list:
    barrier = threading.Barrier(n)
    results: list = [None] * n
    errors: list = []

    def run(i: int) -> None:
        try:
            barrier.wait()
            results[i] = fn(i)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors, errors
    return results


def test_two_workers_run_each_job_once(db):
    lock = threading.Lock()
    ran: list[str] = []

    def make(name: str):
        def job(db):
            with lock:
                ran.append(name)
            time.sleep(0.2)
        return jobs_mod.Job(name, job, 3600)

    js = [make(f"t.job{i}") for i in range(6)]
    outs = _race(lambda i: worker.run_pass(T0, f"worker-{i}", js, threads=3))
    assert sorted(ran) == sorted(j.name for j in js)  # each job exactly once
    for j in js:
        assert sorted(o[j.name] for o in outs) == ["ok", "skipped"]


def test_tick_and_outbox_race_rents_one_server(db, make_user, monkeypatch):
    from agora.core.groups import create_group
    from agora.modules.workspaces import lifecycle, providers
    from agora.modules.workspaces.models import Workspace, WorkspaceKey

    monkeypatch.setenv("AGORA_WORKSPACES_ACCESS", "public")
    fake = providers.FakeVpsProvider()
    real_create = fake.create_instance

    def slow_create(*a, **kw):
        time.sleep(0.5)  # widen the window between lookup and create
        return real_create(*a, **kw)

    monkeypatch.setattr(fake, "create_instance", slow_create)
    providers.set_provider(fake)
    try:
        admin = make_user("Ada")
        g = create_group(db, "Lab", admin.id, [], ai_policy="read")
        ws = Workspace(group_id=g.id, created_by=admin.id, provider="fake", region="ams", plan="small-1c-2g",
                       template="files", monthly_price_minor=1200, state="provisioning", hostname="ws.example")
        db.add(ws)
        db.flush()
        db.add(WorkspaceKey(workspace_id=ws.id, user_id=admin.id, age_recipient="age1" + "q" * 58, fingerprint="f"))
        sideeffects.enqueue(db, lifecycle.CREATE_EFFECT, {"workspace_id": ws.id, "since": T0.isoformat()})
        db.info.pop("agora_sideeffects_pending", None)  # leave it to the worker job, not the after_commit hook
        db.commit()

        js = [jobs_mod.Job("workspaces.tick", lifecycle.tick, 60),
              jobs_mod.Job("core.run_side_effects", sideeffects.run_pending, 60)]
        now = datetime.now(UTC)  # the outbox row is due at the real time it was enqueued
        outs = _race(lambda i: worker.run_pass(now, f"worker-{i}", js, threads=2))
        for name in ("workspaces.tick", "core.run_side_effects"):
            assert sorted(o[name] for o in outs) == ["ok", "skipped"]
        assert ("find_by_label", lifecycle.instance_label(ws)) in fake.calls
        assert len([c for c in fake.calls if c[0] == "create"]) == 1
        s = session_factory()()
        try:
            assert s.get(Workspace, ws.id).instance_id in fake.instances and len(fake.instances) == 1
        finally:
            s.close()
    finally:
        providers.set_provider(None)
