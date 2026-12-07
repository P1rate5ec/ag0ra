"""Wave-3 integration: an AI agent principal (bring-your-own agent with an Agent Passport and an allowance) is
refused on every human-only action across requests, governance, ledger, payments, escrow and passport, while
spending inside its allowance is allowed and reserved. Real modules through the HTTP API."""
from __future__ import annotations

from tests.conftest import auth

MS = [{"amount_minor": 800, "description": "dataset question"}]


def _world(client, make_user):
    owner, peer = make_user("Olivia Owner"), make_user("Pat Peer")
    agent = client.post("/v1/byoagent/agents", json={"name": "Scout"}, headers=auth(owner)).json()
    r = client.put(f"/v1/passport/agents/{agent['id']}/allowance", headers=auth(owner),
                   json={"per_tx_minor": 1000, "per_day_minor": 1500, "per_month_minor": 5000,
                         "purposes": ["escrow:dataset:USD"], "counterparties": None, "currency": "USD"})
    assert r.status_code == 200, r.text
    return owner, peer, agent, auth(agent["user_id"])


def test_agent_is_refused_on_every_human_only_action(client, make_user):
    owner, peer, agent, bot = _world(client, make_user)
    passport = client.get(f"/v1/passport/{agent['id']}")  # public and says it is an AI
    assert passport.status_code == 200 and passport.json()["is_ai"] is True
    assert passport.json()["owner"]

    # set up human-made objects the agent will try to act on
    group = client.post("/v1/groups", json={"name": "Lab"}, headers=auth(owner)).json()
    req = client.post("/v1/requests", json={"to_user_id": owner.id, "note": "hello"}, headers=auth(peer)).json()
    prop = client.post(f"/v1/governance/groups/{group['id']}/proposals", headers=auth(owner),
                       json={"title": "Adopt a rule", "action": "custom", "payload": {}})
    assert prop.status_code == 201, prop.text
    agreement = client.post("/v1/ledger/agreements", json={"group_id": group["id"]}, headers=auth(owner))
    assert agreement.status_code == 201, agreement.text
    wallet = client.get("/v1/payments/me/wallet", headers=auth(owner)).json()["wallet_id"]
    deal = client.post("/v1/escrow/deals", json={"seller_id": peer.id, "title": "t", "purpose": "dataset",
                                                 "milestones": MS}, headers=auth(owner)).json()
    client.post(f"/v1/escrow/deals/{deal['id']}/propose", headers=auth(owner))

    refused = [
        ("post", "/v1/requests", {"to_user_id": peer.id, "note": "I am a bot"}),
        ("post", f"/v1/requests/{req['id']}/accept", None),
        ("post", f"/v1/governance/groups/{group['id']}/proposals", {"title": "x", "action": "custom", "payload": {}}),
        ("post", f"/v1/ledger/agreements/{agreement.json()['id']}/sign", {}),
        ("post", f"/v1/payments/wallets/{wallet}/checkout", {"amount_minor": 500}),
        ("post", f"/v1/escrow/deals/{deal['id']}/sign", None),
        ("post", f"/v1/escrow/deals/{deal['id']}/fund", {}),
        ("put", f"/v1/passport/agents/{agent['id']}/allowance",
         {"per_tx_minor": 9, "per_day_minor": 9, "per_month_minor": 9}),
        ("put", f"/v1/passport/terms/user/{agent['user_id']}", {"offers": []}),
    ]
    pid = prop.json().get("id") or prop.json().get("proposal_id")
    refused.append(("post", f"/v1/governance/proposals/{pid}/vote", {"choice": "yes"}))
    refused.append(("post", "/v1/escrow/deals", {"seller_id": peer.id, "title": "t", "purpose": "dataset",
                                                 "milestones": [{"amount_minor": 1001}]}))  # over per-transaction
    for method, url, body in refused:
        r = client.request(method.upper(), url, json=body, headers=bot)
        assert r.status_code == 403, (method, url, r.status_code, r.text[:200])
    # nothing leaked through: the request is still pending and nobody is connected to the bot
    assert client.get("/v1/requests/connections", headers=auth(peer)).json() == []
    assert client.get("/v1/payments/me/wallet", headers=auth(owner)).json()["balance_minor"] == 0
    d = client.get(f"/v1/escrow/deals/{deal['id']}", headers=auth(owner)).json()
    assert d["state"] == "proposed"


def test_agent_spend_inside_allowance_ok_outside_needs_human(client, make_user):
    owner, peer, _agent, bot = _world(client, make_user)
    body = {"seller_id": peer.id, "title": "Dataset question", "purpose": "dataset", "milestones": MS}

    r = client.post("/v1/escrow/deals", json=body, headers=bot)  # 800 <= per_tx 1000
    assert r.status_code == 200, r.text
    deal = r.json()
    assert deal["state"] == "draft" and deal["total_minor"] == 800
    # the deal still needs human signatures: the agent cannot sign or fund what it drafted
    client.post(f"/v1/escrow/deals/{deal['id']}/propose", headers=bot)
    assert client.post(f"/v1/escrow/deals/{deal['id']}/sign", headers=bot).status_code == 403
    assert client.post(f"/v1/escrow/deals/{deal['id']}/fund", json={}, headers=bot).status_code == 403

    # the first deal reserved 800 of the 1500 day limit: a second 800 is over the day window
    r = client.post("/v1/escrow/deals", json=body, headers=bot)
    assert r.status_code == 403, r.text
    # wrong purpose and over per-transaction are refused too
    assert client.post("/v1/escrow/deals", json={**body, "purpose": "analysis",
                                                 "milestones": [{"amount_minor": 100}]}, headers=bot).status_code == 403
    assert client.post("/v1/escrow/deals", json={**body, "milestones": [{"amount_minor": 1001}]},
                       headers=bot).status_code == 403
    # the refusals became approvals waiting for the owner, visible to the owner only
    approvals = client.get("/v1/byoagent/approvals", headers=auth(owner))
    assert approvals.status_code == 200 and any(a["action"] == "spend" for a in approvals.json()), approvals.text
    assert not any(a.get("action") == "spend" for a in (client.get("/v1/byoagent/approvals", headers=auth(peer)).json() or []))
