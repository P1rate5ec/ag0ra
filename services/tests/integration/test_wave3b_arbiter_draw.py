"""Wave-3b integration: escrow arbiter draw. Matching proposes three arm's-length experts (onboarded profiles; one tied
to the buyer through a shared group is left out), each side strikes one, the remaining expert accepts, the funded deal
is disputed and the drawn arbiter's split decision moves money only to buyer and seller.
Real modules through the HTTP API; only the card provider is the standard fake."""
from __future__ import annotations

import json

import pytest

from tests.conftest import auth


@pytest.fixture(autouse=True)
def _fresh_escrow_providers():
    from agora.modules.escrow import compliance, providers

    providers.set_providers()
    compliance.set_config()
    yield
    providers.set_providers()
    compliance.set_config()


def _onboard(client, user, name: str) -> None:
    for step, data in (
            ("basics", {"display_name": name, "bio": f"{name} works on Bayesian mixed models statistics", "languages": ["English"]}),
            ("research", {"fields": ["statistics"], "methods": ["mixed models", "Bayesian inference"], "topics": ["statistics review"]}),
            ("goals", {"career_stage": "postdoc", "goals": ["collaborate"]}),
            ("open", {"open_questions": ["When do mixed models fail to converge?"]})):
        r = client.put("/v1/profile/onboarding", headers=auth(user), json={"step": step, "data": data})
        assert r.status_code == 200, r.text


def test_draw_three_strike_one_each_then_split_decision(client, db, make_user):
    from agora.modules.escrow import providers
    from agora.modules.escrow.models import EscrowDeal

    buyer, seller, eve = make_user("Buyer"), make_user("Seller"), make_user("Eve")
    experts = [make_user(f"Expert {i}") for i in range(4)]
    for i, e in enumerate(experts):
        _onboard(client, e, f"Expert {i}")
    hb, hs = auth(buyer), auth(seller)
    # Expert 0 shares a group with the buyer: not arm's length
    req = client.post("/v1/requests", json={"to_user_id": buyer.id, "note": "Shall we work together?"}, headers=auth(experts[0])).json()
    assert client.post(f"/v1/requests/{req['id']}/accept", headers=hb).status_code == 200
    assert client.post("/v1/groups", json={"name": "Tied", "member_ids": [experts[0].id]}, headers=hb).status_code in (200, 201)

    r = client.post("/v1/escrow/deals", headers=hb, json={
        "seller_id": seller.id, "title": "Bayesian mixed models statistics review", "purpose": "analysis", "currency": "USD",
        "milestones": [{"amount_minor": 100_000, "description": "report", "condition": "both_sign_off"}]})
    assert r.status_code == 200, r.text
    did = r.json()["id"]
    base = f"/v1/escrow/deals/{did}"

    assert client.post(f"{base}/arbiter/draw", headers=auth(eve)).status_code in (403, 404)
    assert client.post(f"{base}/arbiter/strike", json={"candidate_id": experts[1].id}, headers=hb).status_code == 409  # no draw yet
    draw = client.post(f"{base}/arbiter/draw", headers=hb)
    assert draw.status_code == 200, draw.text
    cands = draw.json()["candidates"]
    assert sorted(cands) == sorted(e.id for e in experts[1:])  # three, never the tied expert or a party
    assert client.post(f"{base}/arbiter/strike", json={"candidate_id": cands[0]}, headers=auth(eve)).status_code in (403, 404)
    assert client.post(f"{base}/arbiter/strike", json={"candidate_id": experts[0].id}, headers=hb).status_code == 400
    assert client.post(f"{base}/arbiter/strike", json={"candidate_id": cands[0]}, headers=hb).status_code == 200
    assert client.post(f"{base}/arbiter/strike", json={"candidate_id": cands[1]}, headers=hb).status_code == 409  # one strike each
    assert client.post(f"{base}/arbiter/strike", json={"candidate_id": cands[0]}, headers=hs).status_code == 400  # already struck
    out = client.post(f"{base}/arbiter/strike", json={"candidate_id": cands[1]}, headers=hs)
    assert out.status_code == 200 and out.json()["remaining"] == [cands[2]], out.text
    arb, struck = auth(cands[2]), auth(cands[0])

    # the remaining expert is only nominated: they must accept; a struck candidate cannot take the seat
    assert client.post(f"{base}/arbiter/respond", json={"accept": True}, headers=struck).status_code in (403, 404)
    card = client.get(f"{base}/card", headers=arb)
    assert card.status_code == 200 and card.json()["your_role"] == "arbiter", card.text
    assert client.get(f"{base}/card", headers=struck).status_code == 404
    assert client.post(f"{base}/arbiter/respond", json={"accept": True}, headers=arb).status_code == 200

    # sign, fund (partner webhook), dispute, split decision by the drawn arbiter
    assert client.post(f"{base}/propose", headers=hb).status_code == 200
    assert client.post(f"{base}/sign", headers=hb).status_code == 200
    assert client.post(f"{base}/sign", headers=hs).json()["state"] == "accepted"
    assert client.post(f"{base}/fund", json={}, headers=hb).status_code == 200
    db.expire_all()
    raw = json.dumps({"type": "funded", "hold_ref": db.get(EscrowDeal, did).hold_ref}).encode()
    r = client.post("/v1/escrow/webhooks/card", content=raw, headers={"X-Signature": providers.get_card_provider().sign(raw)})
    assert r.status_code == 200 and r.json()["state"] == "funded", r.text
    assert client.post(f"{base}/dispute", json={"statement": "The model never converged."}, headers=hb).status_code == 200
    decide = f"{base}/arbiter/decide"
    for who in (hb, hs, struck, auth(eve)):
        assert client.post(decide, json={"outcome": "refund_buyer"}, headers=who).status_code in (403, 404)
    r = client.post(decide, json={"outcome": "split", "buyer_bps": 4000}, headers=arb)
    assert r.status_code == 200, r.text
    assert client.get(base, headers=hs).json()["state"] == "closed"
    calls = providers.get_card_provider().calls
    released = [c[1] for c in calls if c[0] == "release"]
    assert sum(c[1]["amount_minor"] for c in calls if c[0] == "refund") == 40_000, calls
    assert sum(x["amount_minor"] for x in released) == 60_000 and {x["to"] for x in released} == {f"seller:{seller.id}"}
    pack = client.get(f"{base}/evidence-pack", headers=hb).json()
    actions = [a["action"] for a in pack["audit_trail"]]
    assert "arbiter_draw_proposed" in actions and "arbiter_nominated" in actions
    assert client.get(f"{base}/evidence-pack", headers=auth(eve)).status_code == 404
