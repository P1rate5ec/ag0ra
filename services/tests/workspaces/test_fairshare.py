"""Usage-based shares (basis points), sponsors, pay-it-forward pool, new lab templates."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from agora.core.errors import BadRequest
from agora.modules.workspaces import fairshare
from agora.modules.workspaces.models import Workspace
from agora.modules.workspaces.templates import TEMPLATES
from tests.conftest import auth

from .conftest import create_body


@pytest.fixture
def transfers(monkeypatch, pay):
    """FakePayments has no transfer: add one on top of it (user wallets are funded by the test)."""
    from agora.modules.payments import api as payments

    log: list[tuple] = []
    done: set[str] = set()

    def transfer(db, src, dst, amount, memo, key):
        if key in done:
            return True
        if pay.balances.get(src, 0) < amount:
            return False
        pay.balances[src] -= amount
        pay.balances[dst] = pay.balances.get(dst, 0) + amount
        done.add(key)
        log.append((src, dst, amount, key))
        return True

    monkeypatch.setattr(payments, "transfer_between_wallets", transfer)
    return log


@pytest.fixture
def ws_row(client, team, pay, vps, db):
    pay.fund(team["group"].id, 5000)
    r = client.post(f"/v1/workspaces/groups/{team['group'].id}", json=create_body(team["admin"].id),
                    headers=auth(team["admin"]))
    assert r.status_code == 201, r.text
    return db.get(Workspace, r.json()["id"])


@pytest.mark.parametrize("usage", [{"a": 1, "b": 1, "c": 1}, {"a": 7, "b": 0, "c": 3}, {"a": 1}, {"x": 999_999, "y": 1}])
def test_basis_points_sum_exactly(usage):
    bp = fairshare.shares_bp(usage)
    assert sum(bp.values()) == 10_000
    assert all(isinstance(v, int) and v >= 0 for v in bp.values())


def test_basis_points_values_and_errors():
    assert fairshare.shares_bp({"a": 1, "b": 1, "c": 1}) == {"a": 3334, "b": 3333, "c": 3333}  # remainder to first id
    assert fairshare.shares_bp({"a": 3, "b": 1}) == {"a": 7500, "b": 2500}
    for bad in ({"a": -1}, {"a": 1.5}, {"a": True}, {}, {"a": 0}):
        with pytest.raises(BadRequest):
            fairshare.shares_bp(bad)  # type: ignore[arg-type]


def test_split_exact_money():
    out = fairshare.split_exact(1200, {"a": 1, "b": 1, "c": 1})
    assert sum(out.values()) == 1200 and sorted(out.values()) == [400, 400, 400]
    out = fairshare.split_exact(1001, {"a": 5000, "b": 3000, "c": 2000})
    assert sum(out.values()) == 1001


def test_usage_mode_routes(client, team, ws_row):
    g, ws = team["group"].id, ws_row
    a, m = team["admin"], team["member"]
    h = auth(a)
    assert client.put(f"/v1/workspaces/{ws.id}/billing-split", json={"mode": "usage"}, headers=h).status_code == 200
    eq = client.get(f"/v1/workspaces/{ws.id}/shares", headers=h).json()["shares"]
    assert sorted(eq.values()) == [600, 600]  # no report yet: equal
    r = client.put(f"/v1/workspaces/{ws.id}/usage", json={"usage": {a.id: 3, m.id: 1}}, headers=h)
    assert r.status_code == 200 and sorted(r.json()["shares_bp"].values()) == [2500, 7500]
    sh = client.get(f"/v1/workspaces/{ws.id}/shares", headers=auth(m)).json()["shares"]
    assert sh == {a.id: 900, m.id: 300} and sum(sh.values()) == 1200
    assert client.get(f"/v1/workspaces/{ws.id}/usage", headers=auth(m)).json()["shares_bp"][a.id] == 7500
    # rules: admins only, members only, outsiders blocked
    assert client.put(f"/v1/workspaces/{ws.id}/usage", json={"usage": {a.id: 1}}, headers=auth(m)).status_code == 403
    assert client.put(f"/v1/workspaces/{ws.id}/usage", json={"usage": {team["outsider"].id: 1}},
                      headers=h).status_code == 400
    assert client.get(f"/v1/workspaces/{ws.id}/usage", headers=auth(team["outsider"])).status_code == 403
    assert g


def test_sponsors_flag_off_by_default(client, team, ws_row):
    r = client.post(f"/v1/workspaces/{ws_row.id}/sponsors", json={"beneficiary_user_id": team["member"].id,
                                                                  "max_monthly_minor": 500}, headers=auth(team["admin"]))
    assert r.status_code == 404 and r.json()["detail"] == "feature not enabled"
    assert client.post("/v1/workspaces/pool/donate", json={"amount_minor": 5}, headers=auth(team["admin"])).status_code == 404


def test_sponsor_covers_share_once_per_period(client, team, ws_row, pay, transfers, db, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_WORKSPACE_SPONSORS", "1")
    a, m = team["admin"], team["member"]
    pay.balances[f"w-user-{a.id}"] = 10_000
    h = auth(a)
    assert client.post(f"/v1/workspaces/{ws_row.id}/sponsors", json={"beneficiary_user_id": m.id, "max_monthly_minor": 500},
                       headers=auth(team["outsider"])).status_code == 403
    assert client.post(f"/v1/workspaces/{ws_row.id}/sponsors", json={"beneficiary_user_id": team["outsider"].id,
                                                                     "max_monthly_minor": 500}, headers=h).status_code == 400
    r = client.post(f"/v1/workspaces/{ws_row.id}/sponsors", json={"beneficiary_user_id": m.id, "max_monthly_minor": 500},
                    headers=h)
    assert r.status_code == 201
    out = client.post(f"/v1/workspaces/{ws_row.id}/sponsors/settle", headers=h).json()["settled"]
    assert out[0]["amount_minor"] == 500 and out[0]["ok"] is True  # capped below the 600 share
    client.post(f"/v1/workspaces/{ws_row.id}/sponsors/settle", headers=h)  # same period: idempotent
    assert len(transfers) == 1
    assert pay.balances[f"w-user-{a.id}"] == 9500
    # revoke: owner only (or admin); then nothing moves
    assert client.delete(f"/v1/workspaces/{ws_row.id}/sponsors/{r.json()['id']}", headers=h).status_code == 200
    assert client.post(f"/v1/workspaces/{ws_row.id}/sponsors/settle", headers=h).json()["settled"] == []


def test_sponsor_insufficient_funds_reports_failure(client, team, ws_row, pay, transfers, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_WORKSPACE_SPONSORS", "1")
    h = auth(team["admin"])
    client.post(f"/v1/workspaces/{ws_row.id}/sponsors", json={"beneficiary_user_id": team["member"].id,
                                                              "max_monthly_minor": 500}, headers=h)
    out = client.post(f"/v1/workspaces/{ws_row.id}/sponsors/settle", headers=h).json()["settled"]
    assert out[0]["ok"] is False and transfers == []


def test_pool_donate_and_staff_grant(client, team, ws_row, pay, transfers, db, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_WORKSPACE_SPONSORS", "1")
    a = team["admin"]
    pay.balances[f"w-user-{a.id}"] = 3000
    assert client.post("/v1/workspaces/pool/donate", json={"amount_minor": 2000}, headers=auth(a)).json()["ok"] is True
    assert client.post("/v1/workspaces/pool/donate", json={"amount_minor": -5}, headers=auth(a)).status_code == 400
    assert pay.balances["w-pool-workspaces"] == 2000
    body = {"workspace_id": ws_row.id, "amount_minor": 1500, "reason": "student group, lower-income country"}
    assert client.post("/v1/workspaces/pool/grant", json=body, headers=auth(a)).status_code == 403  # not staff
    before = pay.balances[f"w-group-{team['group'].id}"]
    assert client.post("/v1/workspaces/pool/grant", json=body, headers=auth(a, "admin")).json()["ok"] is True
    assert pay.balances[f"w-group-{team['group'].id}"] == before + 1500
    from agora.modules.workspaces.models import WorkspaceEvent

    assert db.execute(select(WorkspaceEvent).where(WorkspaceEvent.action == "pool_grant")).scalar_one()


def test_new_lab_templates():
    assert {"lab-bioinformatics", "lab-gpu-ml"} <= set(TEMPLATES)
