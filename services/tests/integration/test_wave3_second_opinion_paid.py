"""Wave-3 integration: Second Opinion paid flow. An expert verified by imported papers (integrations, fake
OpenAlex) opts in with a price; a requester escalates; the expert claims; the escrow deal is signed and funded by
card (processor webhook); the answer is delivered on the deal; acceptance releases the payment.
Real modules through the HTTP API; the paid flag is switched on the way the module's own tests do it."""
from __future__ import annotations

import json

import pytest

from tests.conftest import auth

Q = "Why does my CRISPR knockout in HEK293 cells show no phenotype after puromycin selection?"
WORKS = [{"external_id": f"W{i}", "doi": f"10.1/c{i}", "title": f"CRISPR knockout screens in HEK293 cells, part {i}",
          "abstract": "CRISPR genome editing knockout screens with puromycin selection in HEK293 cells.",
          "year": 2024, "topics": [{"name": "CRISPR genome editing", "field": "Biology"}], "coauthor_keys": ["k:x"]}
         for i in range(3)]


@pytest.fixture(autouse=True)
def _world(monkeypatch):
    from agora.modules.escrow import compliance, providers
    from agora.modules.integrations.clients_more import FakeClient, reset_clients, set_client

    monkeypatch.setenv("AGORA_FLAG_SECONDOPINION_PAID", "1")
    providers.set_providers()
    compliance.set_config()
    fake = FakeClient(works={"EX-orcid": WORKS})
    set_client("openalex", fake)
    set_client("orcid", fake)
    yield
    reset_clients()
    providers.set_providers()


def _expert(client, user, price: int) -> None:
    h = auth(user)
    r = client.post("/v1/integrations/openalex/connect", headers=h, json={"consent": True, "account_id": "EX-orcid"})
    assert r.status_code in (200, 201), r.text
    assert client.post("/v1/integrations/openalex/sync", headers=h, json={}).json()["count"] == 3
    r = client.put("/v1/secondopinion/expert", headers=h, json={"fields": ["CRISPR genome editing"], "price_minor": price})
    assert r.status_code == 200 and r.json()["evidence"]["n_works"] == 3, r.text


def test_paid_second_opinion_end_to_end(client, db, make_user):
    from agora.modules.escrow import providers
    from agora.modules.escrow.models import EscrowDeal

    alice, expert, eve = make_user("Alice"), make_user("Dr Expert"), make_user("Eve")
    ha, hx, he = auth(alice), auth(expert), auth(eve)
    _expert(client, expert, price=3_000)
    creds = client.get(f"/v1/secondopinion/experts/{expert.id}", headers=ha).json()
    assert creds["is_registered_expert"] and creds["fields"] == ["CRISPR genome editing"]

    r = client.post("/v1/secondopinion/escalations", headers=ha, json={"question": Q, "max_price_minor": 3_000})
    assert r.status_code in (200, 201), r.text
    eid = r.json()["id"]
    assert client.get(f"/v1/secondopinion/escalations/{eid}", headers=he).status_code == 404
    inbox = client.get("/v1/secondopinion/inbox", headers=hx).json()
    assert eid in json.dumps(inbox)
    assert client.get("/v1/secondopinion/inbox", headers=he).json() == []
    assert client.post(f"/v1/secondopinion/escalations/{eid}/claim", json={"agree_confidentiality": True},
                       headers=he).status_code in (403, 404)
    r = client.post(f"/v1/secondopinion/escalations/{eid}/claim", json={"agree_confidentiality": True}, headers=hx)
    assert r.status_code == 200, r.text

    st = client.get(f"/v1/secondopinion/escalations/{eid}", headers=ha).json()
    assert st["state"] == "claimed" and st["price_minor"] == 3_000
    did = st["payment"]["deal"]["deal_id"]
    deal = client.get(f"/v1/escrow/deals/{did}", headers=hx).json()
    assert deal["buyer_id"] == alice.id and deal["seller_id"] == expert.id and deal["total_minor"] == 3_000
    assert client.get(f"/v1/escrow/deals/{did}", headers=he).status_code == 404

    # money: the requester proposes, both sign, the requester funds by card; funded on the processor webhook
    assert client.post(f"/v1/escrow/deals/{did}/propose", headers=ha).status_code == 200
    assert client.post(f"/v1/escrow/deals/{did}/sign", headers=ha).status_code == 200
    assert client.post(f"/v1/escrow/deals/{did}/sign", headers=hx).json()["state"] == "accepted"
    assert client.post(f"/v1/escrow/deals/{did}/fund", json={}, headers=hx).status_code == 403
    assert client.post(f"/v1/escrow/deals/{did}/fund", json={}, headers=ha).status_code == 200
    db.expire_all()
    raw = json.dumps({"type": "funded", "hold_ref": db.get(EscrowDeal, did).hold_ref}).encode()
    r = client.post("/v1/escrow/webhooks/card", content=raw,
                    headers={"X-Signature": providers.get_card_provider().sign(raw)})
    assert r.status_code == 200 and r.json()["state"] == "funded", r.text

    # answer: only the claimer; it lands on the deal as a delivery
    body = {"text": "Check the guide's cut site against the expressed isoform.", "confidence": 0.8}
    assert client.post(f"/v1/secondopinion/escalations/{eid}/answer", json=body, headers=he).status_code in (403, 404)
    r = client.post(f"/v1/secondopinion/escalations/{eid}/answer", json=body, headers=hx)
    assert r.status_code == 200, r.text
    st = client.get(f"/v1/secondopinion/escalations/{eid}", headers=ha).json()
    assert st["state"] == "answered" and st["answer"]["text"] == body["text"]
    assert st["answer"]["trusted_for_prompt"] is False and st["answer"]["responder"]["user_id"] == expert.id
    assert client.get(f"/v1/escrow/deals/{did}", headers=ha).json()["milestones"][0]["state"] == "delivered"
    assert not [c for c in providers.get_card_provider().calls if c[0] == "release"]  # nothing paid before acceptance

    # acceptance: only the requester; it releases the payment exactly once
    assert client.post(f"/v1/secondopinion/escalations/{eid}/accept", json={"accepted": True},
                       headers=hx).status_code in (403, 404)
    r = client.post(f"/v1/secondopinion/escalations/{eid}/accept", json={"accepted": True}, headers=ha)
    assert r.status_code == 200 and r.json()["state"] == "accepted" and r.json()["payment_state"] == "released", r.text
    client.post(f"/v1/secondopinion/escalations/{eid}/accept", json={"accepted": True}, headers=ha)
    releases = [c[1] for c in providers.get_card_provider().calls if c[0] == "release"]
    assert len(releases) == 1 and releases[0]["amount_minor"] == 3_000 and releases[0]["fee_minor"] == 90
    deal = client.get(f"/v1/escrow/deals/{did}", headers=hx).json()
    assert deal["state"] == "closed" and deal["outcome"] == "released"


def test_blocked_expert_is_not_asked_and_not_visible(client, make_user):
    alice, expert = make_user("Alice"), make_user("Dr Expert")
    _expert(client, expert, price=3_000)
    assert client.post(f"/v1/moderation/blocks/{alice.id}", headers=auth(expert)).status_code == 201
    assert client.get(f"/v1/secondopinion/experts/{expert.id}", headers=auth(alice)).status_code == 404
    r = client.post("/v1/secondopinion/escalations", headers=auth(alice), json={"question": Q, "max_price_minor": 3_000})
    assert r.status_code in (200, 201), r.text
    assert client.get("/v1/secondopinion/inbox", headers=auth(expert)).json() == []
    assert client.post(f"/v1/secondopinion/escalations/{r.json()['id']}/claim", json={"agree_confidentiality": True},
                       headers=auth(expert)).status_code in (403, 404)
