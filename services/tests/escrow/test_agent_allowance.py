"""W3-DEF-1: an agent principal is known to escrow by its User id; passport's allowance is keyed by the agent id."""
from __future__ import annotations

from agora.modules.escrow import dealcard
from tests.conftest import auth

MS = [{"amount_minor": 800}]


def _world(client, make_user, purposes=("escrow:dataset:USD",)):
    owner, peer = make_user("Owner"), make_user("Peer")
    agent = client.post("/v1/byoagent/agents", json={"name": "Scout"}, headers=auth(owner)).json()
    r = client.put(f"/v1/passport/agents/{agent['id']}/allowance", headers=auth(owner),
                   json={"per_tx_minor": 1000, "per_day_minor": 1500, "per_month_minor": 5000,
                         "purposes": list(purposes), "counterparties": None, "currency": "USD"})
    assert r.status_code == 200, r.text
    return owner, peer, agent


def _spend_approvals(client, user):
    return [a for a in client.get("/v1/byoagent/approvals", headers=auth(user)).json() if a["action"] == "spend"]


def test_user_id_maps_to_passport_agent_id(client, make_user, db):
    owner, _peer, agent = _world(client, make_user)
    assert agent["id"] != agent["user_id"]
    assert dealcard._passport_agent_id(db, agent["user_id"]) == agent["id"]
    # humans and unknown ids are never mapped to somebody's agent: passport then refuses them
    assert dealcard._passport_agent_id(db, owner.id) == owner.id
    assert dealcard._passport_agent_id(db, "nope") == "nope"


def test_agent_inside_allowance_creates_draft_and_reserves(client, make_user):
    owner, peer, agent = _world(client, make_user)
    bot = auth(agent["user_id"])
    body = {"seller_id": peer.id, "title": "t", "purpose": "dataset", "milestones": MS}
    r = client.post("/v1/escrow/deals", json=body, headers=bot)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "draft"
    al = client.get(f"/v1/passport/agents/{agent['id']}/allowance", headers=auth(owner)).json()
    assert al["spent_today_minor"] == 800
    assert _spend_approvals(client, owner) == []


def test_agent_outside_allowance_is_refused_and_owner_sees_approval(client, make_user):
    owner, peer, agent = _world(client, make_user)
    bot = auth(agent["user_id"])
    body = {"seller_id": peer.id, "title": "t", "purpose": "dataset", "milestones": [{"amount_minor": 1001}]}
    r = client.post("/v1/escrow/deals", json=body, headers=bot)
    assert r.status_code == 403, r.text
    assert r.json()["needs_human"] is True
    pending = _spend_approvals(client, owner)
    assert len(pending) == 1 and pending[0]["id"] == r.json()["approval_id"]
    assert pending[0]["payload"]["amount_minor"] == 1001
    # no deal was created and nothing was reserved
    assert client.get("/v1/escrow/deals", headers=bot).json() == []
    al = client.get(f"/v1/passport/agents/{agent['id']}/allowance", headers=auth(owner)).json()
    assert al["spent_today_minor"] == 0
    assert _spend_approvals(client, peer) == []


def test_agent_without_allowance_or_revoked_is_refused(client, make_user):
    _owner, peer, agent = _world(client, make_user, purposes=())
    bot = auth(agent["user_id"])
    body = {"seller_id": peer.id, "title": "t", "purpose": "dataset", "milestones": MS}
    assert client.post("/v1/escrow/deals", json=body, headers=bot).status_code == 403
    other = make_user("Loose bot", is_agent=True)  # an agent user with no owner and no passport
    assert client.post("/v1/escrow/deals", json=body, headers=auth(other)).status_code == 403
