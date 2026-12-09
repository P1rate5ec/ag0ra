from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from agora.core import sideeffects
from agora.core.errors import BadRequest, Conflict
from agora.modules.workspaces import lifecycle, service
from agora.modules.workspaces.models import WorkspaceCharge, WorkspaceEvent

from .conftest import pubkey

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def _create(db, team, **kw):
    a = team["admin"]
    ws = service.create_workspace(db, team["group"].id, a.id, region="fra", plan="small-1c-2g", template="files",
                                  admin_keys=[{"user_id": a.id, "public_key": pubkey()}], now=T0, **kw)
    sideeffects.drain(db)  # what the route's commit does: the server is rented after commit (audit H3)
    db.refresh(ws)
    return ws


def test_full_lifecycle(db, team, pay, vps, chat):
    ws = _create(db, team)
    assert ws.state == "awaiting_funds" and ws.monthly_price_minor == 1200
    lifecycle.tick(db, T0)
    assert ws.state == "awaiting_funds"

    pay.fund(team["group"].id, 1200)
    lifecycle.tick(db, T0)
    assert ws.state == "provisioning" and ws.instance_id in vps.instances
    assert "#cloud-config" in vps.instances[ws.instance_id]["user_data"]
    lifecycle.tick(db, T0)
    assert ws.state == "active"
    assert any("workspace is ready" in m["content"] for m in str_msgs(chat))

    # 6 days before renewal with an empty wallet: one reminder, not repeated
    lifecycle.tick(db, T0 + timedelta(days=24))
    assert ws.state == "low_balance"
    lifecycle.tick(db, T0 + timedelta(days=25))
    lowb = [e for e in events(db, ws) if e.action == "low_balance_reminder"]
    assert len(lowb) == 1

    # due and unpaid -> grace (default 14 days)
    lifecycle.tick(db, T0 + timedelta(days=30))
    assert ws.state == "grace" and ws.grace_days == 14
    lifecycle.tick(db, T0 + timedelta(days=40))
    assert ws.state == "grace"
    lifecycle.tick(db, T0 + timedelta(days=44, minutes=1))
    assert ws.state == "paused"
    # snapshot taken BEFORE halt, nothing destroyed
    actions = [c[0] for c in vps.calls]
    assert actions.index("snapshot") < actions.index("halt") and "destroy" not in actions
    assert ws.snapshot_ids

    pay.fund(team["group"].id, 1200)
    lifecycle.tick(db, T0 + timedelta(days=50))
    assert ws.state == "active"
    assert [e.action for e in events(db, ws)][-1] == "resumed"


def str_msgs(chat):
    return [{"content": str(m)} for msgs in chat.messages.values() for m in msgs]


def events(db, ws):
    return db.execute(select(WorkspaceEvent).where(WorkspaceEvent.workspace_id == ws.id)
                      .order_by(WorkspaceEvent.created_at)).scalars().all()


def test_billing_idempotent_per_period(db, team, pay, vps):
    pay.fund(team["group"].id, 10_000)
    ws = _create(db, team)
    lifecycle.tick(db, T0)
    assert ws.state == "active"
    for _ in range(3):
        lifecycle.tick(db, T0 + timedelta(days=31))
    charges = db.execute(select(WorkspaceCharge).where(WorkspaceCharge.workspace_id == ws.id)).scalars().all()
    assert [c.period for c in charges] == [0, 1]
    assert pay.balances[f"w-group-{team['group'].id}"] == 10_000 - 2400
    assert len(pay.charges) == 2


def test_renew_from_grace(db, team, pay, vps):
    pay.fund(team["group"].id, 1200)
    ws = _create(db, team, grace_days=3)
    lifecycle.tick(db, T0)
    lifecycle.tick(db, T0 + timedelta(days=30))
    assert ws.state == "grace"
    pay.fund(team["group"].id, 1200)
    lifecycle.tick(db, T0 + timedelta(days=31))
    assert ws.state == "active" and ws.grace_until is None


def test_invalid_transition_raises(db, team, pay, vps):
    ws = _create(db, team)
    with pytest.raises(Conflict):
        lifecycle.transition(db, ws, "paused", "x")


def test_provision_failure_keeps_paid_period(db, team, pay, vps):
    vps.fail_create = True
    pay.fund(team["group"].id, 1200)
    ws = _create(db, team)
    assert ws.state == "failed"
    vps.fail_create = False
    lifecycle.transition(db, ws, "awaiting_funds", "retry")
    lifecycle.tick(db, T0)
    assert ws.state == "provisioning"
    assert len(pay.charges) == 1  # not charged twice


def test_payments_missing_degrades(db, team, vps, monkeypatch):
    monkeypatch.setattr(lifecycle, "ensure_wallet", lambda db, ws: None)
    ws = _create(db, team)
    assert ws.state == "awaiting_funds"


def test_wipe_destroys_instance_and_snapshots(db, team, pay, vps):
    pay.fund(team["group"].id, 1200)
    ws = _create(db, team)
    lifecycle.tick(db, T0)
    vps.snapshot(ws.instance_id, f"manual {ws.instance_id}")
    service.request_end(db, ws, team["admin"].id)
    with pytest.raises(BadRequest):
        service.confirm_end(db, ws, team["admin"].id, "wrong name")
    service.confirm_end(db, ws, team["admin"].id, "Lab Group")
    assert ws.state == "ended" and not vps.instances and not vps.snapshots


def test_manual_provider_creates_operator_task(db, team, pay):
    from agora.modules.workspaces.models import OperatorTask

    pay.fund(team["group"].id, 5000)
    a = team["admin"]
    ws = service.create_workspace(db, team["group"].id, a.id, region="is-rey", plan="manual-small", template="code",
                                  admin_keys=[{"user_id": a.id, "public_key": pubkey()}], provider="manual", now=T0)
    assert ws.state == "provisioning"
    task = db.execute(select(OperatorTask)).scalars().one()
    assert task.action == "create" and "#cloud-config" in task.details["user_data"]
    lifecycle.tick(db, T0)
    assert ws.state == "provisioning"
    service.complete_task(db, task.id, "staff", {"status": "running", "main_ip": "198.51.100.7"})
    lifecycle.tick(db, T0)
    assert ws.state == "active" and ws.main_ip == "198.51.100.7"


def test_shares_sum_to_price(db, team, pay, vps):
    ws = _create(db, team)
    ws.monthly_price_minor = 1001
    shares = service.member_shares(db, ws)
    assert sum(shares.values()) == 1001 and len(shares) == 2
    service.set_split(db, ws, team["admin"].id, {"mode": "custom", "shares": {team["admin"].id: 2,
                                                                             team["member"].id: 1}})
    s = service.member_shares(db, ws)
    assert sum(s.values()) == 1001 and s[team["admin"].id] == 667
    service.set_split(db, ws, team["admin"].id, {"mode": "one_payer", "payer_id": team["member"].id})
    assert service.member_shares(db, ws) == {team["member"].id: 1001}
