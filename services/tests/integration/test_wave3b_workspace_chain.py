"""Wave-3b integration: a group rents a workspace and pays for it from its real group wallet (payments module, fake
checkout), the fake VPS provider comes up, the URL is posted to the group chat, and the monthly price is split by
reported usage. Real modules through the HTTP API; only the VPS and payment providers are the standard fakes."""
from __future__ import annotations

import base64
import os

import pytest

from tests.conftest import auth


@pytest.fixture
def vps():
    from agora.modules.workspaces import providers

    fake = providers.FakeVpsProvider()
    providers.set_provider(fake)
    yield fake
    providers.set_provider(None)


def _fund_group(client, user, gid: str, amount: int) -> str:
    from agora.modules.payments.providers import get_provider

    wid = client.get(f"/v1/payments/groups/{gid}/wallet", headers=auth(user)).json()["wallet_id"]
    r = client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": amount}, headers=auth(user))
    assert r.status_code == 200, r.text
    body, headers = get_provider("fake").make_webhook(r.json()["url"].rsplit("/", 1)[-1])
    assert client.post("/v1/payments/webhooks/fake", content=body, headers=headers).status_code == 200
    return wid


def _balance(client, user, gid: str) -> int:
    return client.get(f"/v1/payments/groups/{gid}/wallet", headers=auth(user)).json()["balance_minor"]


def test_workspace_paid_from_group_wallet_then_usage_shares(client, make_user, vps, chat):
    ada, ben, out, staff = make_user("Ada"), make_user("Ben"), make_user("Out"), make_user("Staff")
    ha, hb, ho, hs = auth(ada), auth(ben), auth(out), auth(staff, "admin")
    req = client.post("/v1/requests", json={"to_user_id": ada.id, "note": "Join your lab?"}, headers=hb).json()
    assert client.post(f"/v1/requests/{req['id']}/accept", headers=ha).status_code == 200
    g = client.post("/v1/groups", json={"name": "Lab Group", "member_ids": [ben.id]}, headers=ha)
    assert g.status_code in (200, 201), g.text
    gid = g.json()["id"]
    body = {"region": "ams", "plan": "small-1c-2g", "template": "mix", "upload_rules": ["strip_metadata"],
            "admin_keys": [{"user_id": ada.id, "public_key": base64.b64encode(os.urandom(32)).decode()}]}

    # only a group admin can rent; with an empty group wallet nothing is provisioned
    assert client.post(f"/v1/workspaces/groups/{gid}", json=body, headers=hb).status_code == 403
    assert client.post(f"/v1/workspaces/groups/{gid}", json=body, headers=ho).status_code == 403
    r = client.post(f"/v1/workspaces/groups/{gid}", json=body, headers=ha)
    assert r.status_code == 201, r.text
    ws = r.json()
    w = f"/v1/workspaces/{ws['id']}"
    assert ws["state"] == "awaiting_funds" and "public_key" not in str(ws["admin_keys"])
    price = client.get(w + "/shares", headers=hb).json()["monthly_price_minor"]
    assert price > 0 and vps.instances == {}

    # the group tops up its wallet through payments; the next tick charges exactly one period and creates the server
    _fund_group(client, ada, gid, price + 500)
    assert _balance(client, ada, gid) == price + 500
    assert client.post("/v1/workspaces/admin/tick", headers=ha).status_code == 403
    assert client.post("/v1/workspaces/admin/tick", headers=hs).status_code == 200
    assert _balance(client, ada, gid) == 500
    assert len(vps.instances) == 1
    for _ in range(3):  # re-running the tick never charges the same period twice
        assert client.post("/v1/workspaces/admin/tick", headers=hs).status_code == 200
    assert _balance(client, ada, gid) == 500
    assert client.get(w, headers=hb).json()["state"] == "active"
    assert client.get(w, headers=ho).status_code == 403
    actions = [e["action"] for e in client.get(w + "/events", headers=hb).json()["events"]]
    assert actions[0] == "requested" and "charged" in actions
    assert client.post(f"/v1/workspaces/groups/{gid}", json=body, headers=ha).status_code == 409  # one per group

    # usage-based split: equal until usage is reported, then proportional and always summing to the price
    assert client.put(w + "/billing-split", json={"mode": "usage"}, headers=hb).status_code == 403
    assert client.put(w + "/billing-split", json={"mode": "usage"}, headers=ha).status_code == 200
    eq = client.get(w + "/shares", headers=ha).json()["shares"]
    assert sum(eq.values()) == price and abs(eq[ada.id] - eq[ben.id]) <= 1
    assert client.put(w + "/usage", json={"usage": {ada.id: 1}}, headers=hb).status_code == 403
    assert client.put(w + "/usage", json={"usage": {out.id: 1}}, headers=ha).status_code in (400, 403)
    u = client.put(w + "/usage", json={"usage": {ada.id: 3, ben.id: 1}}, headers=ha)
    assert u.status_code == 200 and u.json()["shares_bp"] == {ada.id: 7500, ben.id: 2500}, u.text
    sh = client.get(w + "/shares", headers=hb).json()["shares"]
    assert sum(sh.values()) == price and sh[ada.id] > sh[ben.id] and abs(sh[ada.id] - 3 * sh[ben.id]) <= 3
    assert client.post(w + "/export", headers=ho).status_code == 403
    assert client.post(w + "/export", headers=hb).status_code == 202
