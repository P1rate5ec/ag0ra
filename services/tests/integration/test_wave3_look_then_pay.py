"""Wave-3 integration: Look, Then Pay through escrow and seal. Listing -> purchase -> sealed key deposit ->
card funding (processor webhook) -> scripted check -> key and money change hands together, or refund and wipe.
Real modules through the HTTP API; the card processor, the ground and the checker are the standard fakes.
The feature flag is switched on the way the module's own tests do it."""
from __future__ import annotations

import base64
import hashlib
import json

import pytest

from tests.conftest import auth

SHA = hashlib.sha256(b"dataset.parquet").hexdigest()
KEY = base64.b64encode(b"k" * 32).decode()
LISTING = {"title": "Cohort", "descriptor": {"licence": "internal research"}, "artifact_sha256": SHA,
           "price_minor": 50_000,
           "assertions": [{"id": "rows", "kind": "row_count_at_least", "params": {"min": 1000}},
                          {"id": "cols", "kind": "columns_include", "params": {"columns": ["age", "dx"]}}]}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    from agora.modules.escrow import compliance, providers
    from agora.modules.lookthenpay import checker

    providers.set_providers()
    compliance.set_config()
    checker.set_backends()
    monkeypatch.setenv("AGORA_FLAG_LOOKTHENPAY", "1")
    yield
    providers.set_providers()
    checker.set_backends()


def _funded_purchase(client, db, buyer, seller, rows: int) -> dict:
    from agora.modules.escrow import providers
    from agora.modules.escrow.models import EscrowDeal
    from agora.modules.lookthenpay import checker

    checker.get_ground().measured[SHA] = {"rows": rows, "columns": ["age", "dx", "site"]}
    r = client.post("/v1/lookthenpay/listings", json=LISTING, headers=auth(seller))
    assert r.status_code == 200, r.text
    r = client.post(f"/v1/lookthenpay/listings/{r.json()['id']}/purchase", headers=auth(buyer))
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert client.post(f"/v1/lookthenpay/purchases/{pid}/fund", headers=auth(buyer)).status_code == 409  # no deposit yet
    r = client.post(f"/v1/lookthenpay/purchases/{pid}/deposit", headers=auth(seller),
                    json={"key_b64": KEY, "ciphertext_location": "s3://bucket/cohort.enc"})
    assert r.status_code == 200 and r.json()["state"] == "deposited", r.text
    p = r.json()
    assert client.post(f"/v1/lookthenpay/purchases/{pid}/fund", headers=auth(seller)).status_code == 403
    # checking before the money is locked must not release anything
    client.post(f"/v1/lookthenpay/purchases/{pid}/check", headers=auth(buyer))
    assert client.get(f"/v1/lookthenpay/purchases/{pid}/key", headers=auth(buyer)).status_code in (403, 404, 409)
    assert client.post(f"/v1/lookthenpay/purchases/{pid}/fund", headers=auth(buyer)).status_code == 200
    db.expire_all()
    raw = json.dumps({"type": "funded", "hold_ref": db.get(EscrowDeal, p["deal_id"]).hold_ref}).encode()
    r = client.post("/v1/escrow/webhooks/card", content=raw,
                    headers={"X-Signature": providers.get_card_provider().sign(raw)})
    assert r.status_code == 200 and r.json()["state"] == "funded", r.text
    return p


def test_pass_hands_over_key_and_money_together(client, db, make_user):
    from agora.modules.escrow import providers

    buyer, seller, eve = make_user("Buyer"), make_user("Seller"), make_user("Eve")
    p = _funded_purchase(client, db, buyer, seller, rows=5000)
    pid, did, sid = p["id"], p["deal_id"], p["key_seal_id"]
    # before the check: the buyer has no key by any route, outsiders see nothing
    assert client.get(f"/v1/lookthenpay/purchases/{pid}/key", headers=auth(buyer)).status_code in (403, 404, 409)
    assert client.get(f"/v1/seal/{sid}/payload", headers=auth(buyer)).status_code in (403, 404, 409)
    for path in (f"/v1/lookthenpay/purchases/{pid}", f"/v1/escrow/deals/{did}", f"/v1/seal/{sid}"):
        assert client.get(path, headers=auth(eve)).status_code in (403, 404), path
    assert client.post(f"/v1/lookthenpay/purchases/{pid}/check", headers=auth(eve)).status_code == 404

    r = client.post(f"/v1/lookthenpay/purchases/{pid}/check", headers=auth(buyer))
    assert r.status_code == 200 and r.json()["state"] == "exchanged", r.text
    assert r.json()["results"] == {"rows": True, "cols": True}  # pass/fail only, never measured values
    assert client.get(f"/v1/lookthenpay/purchases/{pid}/key", headers=auth(buyer)).json() == {"key_b64": KEY}
    assert client.get(f"/v1/lookthenpay/purchases/{pid}/key", headers=auth(eve)).status_code == 404
    deal = client.get(f"/v1/escrow/deals/{did}", headers=auth(seller)).json()
    assert deal["milestones"][0]["state"] == "released" and deal["total_minor"] == 50_000
    pay = deal["milestones"][0]["payout"]
    assert pay["seller_net"] + pay["fee"] == 50_000 and pay["fee"] == 1_500
    client.post(f"/v1/lookthenpay/purchases/{pid}/check", headers=auth(seller))  # repeat: no second payout
    calls = providers.get_card_provider().calls
    assert len([c for c in calls if c[0] == "release"]) == 1 and not [c for c in calls if c[0] == "refund"]
    assert client.post(f"/v1/lookthenpay/purchases/{pid}/abandon", headers=auth(buyer)).status_code in (400, 409)


def test_fail_refunds_buyer_wipes_ground_and_keeps_key_sealed(client, db, make_user):
    from agora.modules.escrow import providers
    from agora.modules.lookthenpay import checker

    buyer, seller = make_user("Buyer"), make_user("Seller")
    p = _funded_purchase(client, db, buyer, seller, rows=10)
    pid = p["id"]
    r = client.post(f"/v1/lookthenpay/purchases/{pid}/check", headers=auth(seller))
    assert r.status_code == 200 and r.json()["state"] == "refunded", r.text
    assert r.json()["results"] == {"rows": False, "cols": True}
    assert client.get(f"/v1/lookthenpay/purchases/{pid}/key", headers=auth(buyer)).status_code in (403, 404, 409)
    assert client.get(f"/v1/seal/{p['key_seal_id']}/payload", headers=auth(buyer)).status_code in (403, 404, 409)
    deal = client.get(f"/v1/escrow/deals/{p['deal_id']}", headers=auth(buyer)).json()
    assert deal["milestones"][0]["state"] == "refunded"
    calls = providers.get_card_provider().calls
    assert sum(c[1]["amount_minor"] for c in calls if c[0] == "refund") == 50_000
    assert not [c for c in calls if c[0] == "release"]
    assert checker.get_ground().sessions[r.json()["ground_session_id"]]["wiped"]


def test_blocked_buyer_and_agents_cannot_purchase(client, make_user):
    buyer, seller, bot = make_user("Buyer"), make_user("Seller"), make_user("AI", is_agent=True)
    lid = client.post("/v1/lookthenpay/listings", json=LISTING, headers=auth(seller)).json()["id"]
    assert client.post(f"/v1/lookthenpay/listings/{lid}/purchase", headers=auth(bot)).status_code == 403
    assert client.post("/v1/lookthenpay/listings", json=LISTING, headers=auth(bot)).status_code == 403
    assert client.post(f"/v1/lookthenpay/listings/{lid}/purchase", headers=auth(seller)).status_code in (400, 403, 409)
    assert client.post(f"/v1/moderation/blocks/{buyer.id}", headers=auth(seller)).status_code == 201
    assert client.post(f"/v1/lookthenpay/listings/{lid}/purchase", headers=auth(buyer)).status_code in (403, 404)
