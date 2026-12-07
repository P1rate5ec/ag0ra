"""Wave-3 integration: the money chain across payments (wallet top-up by fake checkout) and escrow
(deal -> fund -> deliver -> approve, and dispute -> named arbiter). Real modules through the HTTP API;
only the payment/card providers are the standard fakes."""
from __future__ import annotations

import hashlib
import json

import pytest

from tests.conftest import auth

H = hashlib.sha256(b"results.csv").hexdigest()


@pytest.fixture(autouse=True)
def _fresh_escrow_providers():
    from agora.modules.escrow import compliance, providers

    providers.set_providers()
    compliance.set_config()
    yield
    providers.set_providers()
    compliance.set_config()


def _topup(client, user, amount: int) -> str:
    from agora.modules.payments.providers import get_provider

    wid = client.get("/v1/payments/me/wallet", headers=auth(user)).json()["wallet_id"]
    r = client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": amount}, headers=auth(user))
    assert r.status_code == 200, r.text
    assert client.get("/v1/payments/me/wallet", headers=auth(user)).json()["balance_minor"] == 0
    body, headers = get_provider("fake").make_webhook(r.json()["url"].rsplit("/", 1)[-1])
    assert client.post("/v1/payments/webhooks/fake", content=body, headers=headers).status_code == 200
    # a replayed webhook must not credit twice
    assert client.post("/v1/payments/webhooks/fake", content=body, headers=headers).status_code == 200
    return wid


def _deal(client, buyer, seller, **kw) -> str:
    body = {"seller_id": seller.id, "title": "Re-run my analysis", "purpose": "analysis", "currency": "USD",
            "milestones": [{"amount_minor": 60_000, "description": "code", "condition": "hash_match",
                            "params": {"sha256": H}},
                           {"amount_minor": 40_000, "description": "report", "condition": "both_sign_off"}], **kw}
    r = client.post("/v1/escrow/deals", json=body, headers=auth(buyer))
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _sign_and_fund(client, db, did: str, buyer, seller) -> None:
    from agora.modules.escrow import providers
    from agora.modules.escrow.models import EscrowDeal

    assert client.post(f"/v1/escrow/deals/{did}/propose", headers=auth(buyer)).status_code == 200
    assert client.post(f"/v1/escrow/deals/{did}/sign", headers=auth(buyer)).status_code == 200
    r = client.post(f"/v1/escrow/deals/{did}/sign", headers=auth(seller))
    assert r.status_code == 200 and r.json()["state"] == "accepted", r.text
    r = client.post(f"/v1/escrow/deals/{did}/fund", json={}, headers=auth(buyer))
    assert r.status_code == 200 and r.json()["state"] == "accepted", r.text  # funded only on the partner's webhook
    db.expire_all()
    raw = json.dumps({"type": "funded", "hold_ref": db.get(EscrowDeal, did).hold_ref}).encode()
    r = client.post("/v1/escrow/webhooks/card", content=raw,
                    headers={"X-Signature": providers.get_card_provider().sign(raw)})
    assert r.status_code == 200 and r.json()["state"] == "funded", r.text


def test_topup_then_deal_release_keeps_books_consistent(client, db, make_user):
    from agora.modules.escrow import providers

    buyer, seller, eve = make_user("Buyer"), make_user("Seller"), make_user("Eve")
    wid = _topup(client, buyer, 150_000)
    led = client.get(f"/v1/payments/wallets/{wid}/ledger", headers=auth(buyer)).json()
    assert led["wallet"]["balance_minor"] == 150_000
    assert sum(e["amount_minor"] for e in led["entries"]) == 150_000 and len(led["entries"]) == 1
    assert client.get(f"/v1/payments/wallets/{wid}/ledger", headers=auth(seller)).status_code == 403

    did = _deal(client, buyer, seller)
    _sign_and_fund(client, db, did, buyer, seller)
    assert client.get(f"/v1/escrow/deals/{did}", headers=auth(eve)).status_code == 404
    base = f"/v1/escrow/deals/{did}/milestones"
    m1, m2 = [m["id"] for m in client.get(f"/v1/escrow/deals/{did}", headers=auth(buyer)).json()["milestones"]]
    assert client.post(f"{base}/{m1}/approve", headers=auth(buyer)).status_code in (400, 409)  # nothing delivered yet
    assert client.post(f"{base}/{m1}/deliver", json={"file_hashes": [H]}, headers=auth(seller)).status_code == 200
    assert client.post(f"{base}/{m1}/approve", headers=auth(buyer)).status_code == 200
    assert client.post(f"{base}/{m2}/deliver", json={}, headers=auth(seller)).status_code == 200
    r = client.post(f"{base}/{m2}/approve", headers=auth(buyer))
    d = r.json()
    assert d["state"] == "closed" and d["outcome"] == "released", r.text
    payouts = [m["payout"] for m in d["milestones"]]
    assert sum(p["seller_net"] + p["fee"] for p in payouts) == d["total_minor"] == 100_000
    assert sum(p["fee"] for p in payouts) == 3_000
    assert len([c for c in providers.get_card_provider().calls if c[0] == "release"]) == 2
    # the deal ran on the card rail: Agora wallets are a separate book and must be untouched by it
    assert client.get("/v1/payments/me/wallet", headers=auth(buyer)).json()["balance_minor"] == 150_000
    assert client.get("/v1/payments/me/wallet", headers=auth(seller)).json()["balance_minor"] == 0
    assert did in str(client.get("/v1/escrow/deals", headers=auth(seller)).json())
    assert client.get("/v1/escrow/deals", headers=auth(eve)).json() == []


def test_dispute_goes_to_named_arbiter_who_can_only_split(client, db, make_user):
    buyer, seller, arb, eve = make_user("Buyer"), make_user("Seller"), make_user("Arbiter"), make_user("Eve")
    did = _deal(client, buyer, seller, arbiter_id=arb.id)
    card = client.get(f"/v1/escrow/deals/{did}/card", headers=auth(arb))
    assert card.status_code == 200 and card.json()["your_role"] == "arbiter", card.text
    assert client.get(f"/v1/escrow/deals/{did}/card", headers=auth(eve)).status_code == 404
    # an outsider cannot take the arbiter's seat
    assert client.post(f"/v1/escrow/deals/{did}/arbiter/respond", json={"accept": True},
                       headers=auth(eve)).status_code in (403, 404)
    r = client.post(f"/v1/escrow/deals/{did}/arbiter/respond", json={"accept": True}, headers=auth(arb))
    assert r.status_code == 200, r.text
    _sign_and_fund(client, db, did, buyer, seller)

    decide = f"/v1/escrow/deals/{did}/arbiter/decide"
    assert client.post(decide, json={"outcome": "pay_seller"}, headers=auth(arb)).status_code in (400, 409)  # no dispute
    r = client.post(f"/v1/escrow/deals/{did}/dispute", json={"statement": "The code never ran."}, headers=auth(buyer))
    assert r.status_code == 200, r.text
    assert client.get(f"/v1/escrow/deals/{did}", headers=auth(buyer)).json()["state"] == "disputed"
    assert client.post(f"/v1/escrow/deals/{did}/dispute", json={"statement": "x"}, headers=auth(eve)).status_code == 404
    for who in (buyer, seller, eve):
        r = client.post(decide, json={"outcome": "refund_buyer"}, headers=auth(who))
        assert r.status_code in (403, 404), (who.display_name, r.status_code, r.text)
    assert client.post(decide, json={"outcome": "split", "buyer_bps": 5000, "destination": "acct_evil"},
                       headers=auth(arb)).status_code == 422
    r = client.post(decide, json={"outcome": "split", "buyer_bps": 2500}, headers=auth(arb))
    assert r.status_code == 200, r.text
    d = client.get(f"/v1/escrow/deals/{did}", headers=auth(seller)).json()
    assert d["state"] == "closed", d
    pack = client.get(f"/v1/escrow/deals/{did}/evidence-pack", headers=auth(buyer))
    assert pack.status_code == 200 and pack.json()["deal_card"]["deal_id"] == did
    assert client.get(f"/v1/escrow/deals/{did}/evidence-pack", headers=auth(eve)).status_code == 404
    from agora.modules.escrow import providers

    calls = providers.get_card_provider().calls
    refunded = sum(c[1]["amount_minor"] for c in calls if c[0] == "refund")
    released = [c[1] for c in calls if c[0] == "release"]
    assert refunded == 25_000, calls
    assert sum(x["amount_minor"] for x in released) == 75_000 and sum(x["fee_minor"] for x in released) == 2_250
    assert {x["to"] for x in released} == {f"seller:{seller.id}"}  # money only ever goes to buyer or seller
