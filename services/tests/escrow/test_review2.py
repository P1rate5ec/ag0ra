"""Review 736d350 round 2: the named arbiter can see the deal it must accept; money routes refuse AI agents;
crypto deals use the configured node's network."""
import pytest

from agora.core.config import get_settings
from agora.core.errors import BadRequest
from agora.modules.escrow import api, compliance, service
from tests.conftest import auth


@pytest.fixture(autouse=True)
def _production_config():
    compliance.set_config()
    yield


def _proposed(db, buyer, seller, arbiter):
    did = api.create_deal(db, buyer.id, seller.id, "deal", [{"amount_minor": 1000}], arbiter_id=arbiter.id)["id"]
    service.propose(db, did, buyer.id)
    db.commit()
    return did


def test_named_arbiter_sees_lists_and_accepts_the_deal(client, db, make_user):
    buyer, seller, arb, outsider = make_user(), make_user(), make_user(), make_user()
    did = _proposed(db, buyer, seller, arb)
    r = client.get(f"/v1/escrow/deals/{did}", headers=auth(arb))
    assert r.status_code == 200, r.text
    assert r.json()["your_role"] == "arbiter" and r.json()["arbiter"]["status"] == "nominated"
    listed = client.get("/v1/escrow/deals", headers=auth(arb)).json()
    assert [(d["id"], d["your_role"]) for d in listed] == [(did, "arbiter")]
    assert client.get(f"/v1/escrow/deals/{did}/audit", headers=auth(arb)).status_code == 200
    assert client.get(f"/v1/escrow/deals/{did}", headers=auth(outsider)).status_code == 404
    assert client.get("/v1/escrow/deals", headers=auth(outsider)).json() == []
    assert client.get("/v1/escrow/deals", headers=auth(buyer)).json()[0]["your_role"] == "buyer"
    r = client.post(f"/v1/escrow/deals/{did}/arbiter/respond", json={"accept": True}, headers=auth(arb))
    assert r.status_code == 200, r.text
    assert client.get(f"/v1/escrow/deals/{did}", headers=auth(arb)).json()["arbiter"]["status"] == "accepted"


def test_declined_arbiter_loses_access(client, db, make_user):
    buyer, seller, arb = make_user(), make_user(), make_user()
    did = _proposed(db, buyer, seller, arb)
    assert client.post(f"/v1/escrow/deals/{did}/arbiter/respond", json={"accept": False},
                       headers=auth(arb)).status_code == 200
    assert client.get(f"/v1/escrow/deals/{did}", headers=auth(arb)).status_code == 404
    assert client.get("/v1/escrow/deals", headers=auth(arb)).json() == []


def test_release_on_check_refuses_agents(client, db, make_user):
    buyer, seller = make_user(), make_user()
    agent = make_user(is_agent=True)
    did = api.create_deal(db, buyer.id, seller.id, "deal", [{"amount_minor": 1000}])["id"]
    db.commit()
    mid = api.deal_status(db, did)["milestones"][0]["id"]
    r = client.post(f"/v1/escrow/deals/{did}/milestones/{mid}/release-on-check", headers=auth(agent))
    assert r.status_code == 403
    child = make_user(adult_confirmed=False)
    r = client.post(f"/v1/escrow/deals/{did}/milestones/{mid}/release-on-check", headers=auth(child))
    assert r.status_code == 403


def test_lookthenpay_check_refuses_agents(client, make_user, monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_LOOKTHENPAY", "1")
    agent = make_user(is_agent=True)
    assert client.post("/v1/lookthenpay/purchases/nope/check", headers=auth(agent)).status_code == 403


def test_crypto_deals_follow_the_node_network(db, make_user, monkeypatch):
    buyer, seller = make_user(), make_user()
    s = get_settings()
    monkeypatch.setattr(s, "escrow_chain_provider", "bitcoin_core")
    monkeypatch.setattr(s, "escrow_btc_network", "testnet")
    d = api.create_deal(db, buyer.id, seller.id, "btc", [{"amount_minor": 5000}], rail="crypto", currency="BTC")
    assert d["network"] == "testnet"
    with pytest.raises(BadRequest):
        api.create_deal(db, buyer.id, seller.id, "btc", [{"amount_minor": 5000}], rail="crypto", currency="BTC",
                        network="regtest")
