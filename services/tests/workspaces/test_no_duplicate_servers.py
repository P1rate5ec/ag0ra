"""Audit H3: a database error after the provider rented a server must never lead to a second server."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select

from agora import jobs as jobs_mod
from agora import worker
from agora.core import sideeffects
from agora.core.db import session_factory
from agora.modules.workspaces import lifecycle, service
from agora.modules.workspaces.models import Workspace, WorkspaceEvent

from .conftest import pubkey

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def _creates(vps) -> list:
    return [c for c in vps.calls if c[0] == "create"]


def _new_ws(db, team, pay, fund: bool = True) -> str:
    a = team["admin"]
    if fund:
        pay.fund(team["group"].id, 1200)
    ws = service.create_workspace(db, team["group"].id, a.id, region="fra", plan="small-1c-2g", template="files",
                                  admin_keys=[{"user_id": a.id, "public_key": pubkey()}], now=T0)
    return ws.id


def _tick_job() -> list[jobs_mod.Job]:
    return [jobs_mod.Job("workspaces.tick", lifecycle.tick, 60)]


def _break_flush_after_create(monkeypatch, vps, db_error: bool = True):
    """After the fake provider rented the server, the next write in that transaction fails with a real DB error
    (duplicate primary key on the audit row)."""
    real_audit = lifecycle.audit
    state = {"armed": True}

    def audit(db, ws, action, *a, **kw):
        if action == "instance_created" and state["armed"]:
            state["armed"] = False
            dup = db.execute(select(WorkspaceEvent.id).limit(1)).scalar_one()
            db.add(WorkspaceEvent(id=dup, workspace_id=ws.id, action="boom", details={}))
            db.flush()  # IntegrityError: a genuine database error, not a Python exception
        return real_audit(db, ws, action, *a, **kw)

    monkeypatch.setattr(lifecycle, "audit", audit)
    return state


def test_db_error_after_create_then_next_tick_adopts_the_same_server(db, team, pay, vps, monkeypatch):
    wid = _new_ws(db, team, pay, fund=False)  # awaiting funds: the tick starts provisioning
    db.commit()
    pay.fund(team["group"].id, 1200)
    _break_flush_after_create(monkeypatch, vps)

    out = worker.run_pass(T0, "w1", _tick_job())
    assert out == {"workspaces.tick": "ok"}  # the bad item is logged, the job itself finishes
    assert len(_creates(vps)) == 1
    db.expire_all()
    ws = db.get(Workspace, wid)
    # the "provisioning" mark was committed before the provider call; the instance id was lost with the item
    assert ws.state == "provisioning" and ws.instance_id is None

    out = worker.run_pass(T0.replace(minute=5), "w1", _tick_job())
    db.expire_all()
    ws = db.get(Workspace, wid)
    assert len(_creates(vps)) == 1, "a second server was rented"
    assert ws.instance_id in vps.instances and len(vps.instances) == 1
    assert ("find_by_label", lifecycle.instance_label(ws)) in vps.calls
    assert "instance_adopted" in {e.action for e in db.execute(select(WorkspaceEvent)
                                                              .where(WorkspaceEvent.workspace_id == wid)).scalars()}


def test_one_failing_workspace_does_not_roll_back_the_others(db, team, pay, vps, monkeypatch, make_user):
    from agora.core.groups import create_group

    other_admin = make_user("Zed")
    g2 = create_group(db, "Other Lab", other_admin.id, [], ai_policy="read")
    db.commit()
    w1 = _new_ws(db, team, pay, fund=False)
    w2 = service.create_workspace(db, g2.id, other_admin.id, region="fra", plan="small-1c-2g", template="files",
                                  admin_keys=[{"user_id": other_admin.id, "public_key": pubkey()}], now=T0).id
    db.commit()
    pay.fund(team["group"].id, 1200)
    pay.fund(g2.id, 1200)
    _break_flush_after_create(monkeypatch, vps)  # breaks whichever workspace is created first

    worker.run_pass(T0, "w1", _tick_job())
    db.expire_all()
    rows = {w: db.get(Workspace, w) for w in (w1, w2)}
    assert all(r.state == "provisioning" for r in rows.values())
    assert sum(1 for r in rows.values() if r.instance_id) == 1  # the healthy one kept its server id
    worker.run_pass(T0.replace(minute=5), "w1", _tick_job())
    db.expire_all()
    assert all(db.get(Workspace, w).instance_id for w in (w1, w2))
    assert len(_creates(vps)) == 2 and len(vps.instances) == 2


def test_route_path_creates_after_commit_and_retry_is_idempotent(db, team, pay, vps):
    wid = _new_ws(db, team, pay)
    ws = db.get(Workspace, wid)
    assert ws.state == "provisioning" and ws.instance_id is None and not _creates(vps)  # nothing before commit
    db.commit()  # after_commit runs the queued side effect
    db.expire_all()
    ws = db.get(Workspace, wid)
    assert ws.instance_id in vps.instances
    # the outbox, the tick and a stale retry all converge on the one server
    lifecycle.ensure_instance(db, ws, T0)
    sideeffects.enqueue(db, lifecycle.CREATE_EFFECT, {"workspace_id": wid})
    sideeffects.drain(db)
    lifecycle.tick(db, T0)
    assert len(_creates(vps)) == 1


def test_lost_instance_id_is_recovered_by_the_outbox(db, team, pay, vps):
    wid = _new_ws(db, team, pay)
    db.commit()
    rented = db.get(Workspace, wid).instance_id
    # simulate the old bug: the server exists but its id never reached the database
    s = session_factory()()
    s.get(Workspace, wid).instance_id = None
    s.commit()
    s.close()
    sideeffects.enqueue(db, lifecycle.CREATE_EFFECT, {"workspace_id": wid})
    sideeffects.drain(db)
    db.expire_all()
    assert db.get(Workspace, wid).instance_id == rented and len(_creates(vps)) == 1


def test_failed_lookup_never_creates_blind(db, team, pay, vps, monkeypatch):
    from agora.modules.workspaces.providers import ProviderError

    wid = _new_ws(db, team, pay, fund=False)
    pay.fund(team["group"].id, 1200)

    def down(label):
        raise ProviderError("provider API down")

    monkeypatch.setattr(vps, "find_by_label", down)
    lifecycle.tick(db, T0)
    ws = db.get(Workspace, wid)
    assert ws.state == "provisioning" and ws.instance_id is None and not _creates(vps)
    monkeypatch.undo()
    lifecycle.tick(db, T0)
    assert ws.instance_id and len(_creates(vps)) == 1


def test_wipe_finds_an_unrecorded_server_by_label(db, team, pay, vps):
    wid = _new_ws(db, team, pay)
    db.commit()
    ws = db.get(Workspace, wid)
    ws.instance_id = None  # rented, id lost
    db.flush()
    service.request_end(db, ws, team["admin"].id)
    service.confirm_end(db, ws, team["admin"].id, "Lab Group")
    assert ws.state == "ended" and not vps.instances


def test_manual_provider_adopts_its_operator_task_on_retry(db, team, pay):
    from agora.modules.workspaces.models import OperatorTask

    pay.fund(team["group"].id, 5000)
    a = team["admin"]
    ws = service.create_workspace(db, team["group"].id, a.id, region="is-rey", plan="manual-small", template="code",
                                  admin_keys=[{"user_id": a.id, "public_key": pubkey()}], provider="manual", now=T0)
    first = ws.instance_id
    ws.instance_id = None  # id lost
    assert lifecycle.ensure_instance(db, ws, T0) == first
    assert len(db.execute(select(OperatorTask)).scalars().all()) == 1
