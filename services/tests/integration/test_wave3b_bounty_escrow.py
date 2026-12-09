"""Wave-3b integration: an Outside Testers bounty is paid through escrow. A verified tester's sealed finding is
accepted, which drafts an escrow deal (owner -> tester) with the programme's arbiter nominated; the deal is then
signed, funded on the fake card rail, delivered and approved, and the bounty (less the fee) goes only to the tester.
Real modules through the HTTP API; the paper import and the card provider are the standard fakes."""
from __future__ import annotations

import pytest

from tests.conftest import auth

PROG = {"title": "Break our chemistry tutor", "model_label": "tutor-v2", "domain": "factual_correctness",
        "field": "chemistry", "scope": "Wrong answers on undergraduate stoichiometry", "rules": "No automation",
        "finding_definition": "A reproducible incorrect answer", "bounty_table": {"low": 1000, "high": 10000}}
FINDING = {"title": "Wrong molar mass of water", "body": "Asked for molar mass of H2O, model says 20 g/mol", "severity": "high"}


@pytest.fixture(autouse=True)
def _world(monkeypatch):
    from agora.modules.escrow import compliance, providers

    monkeypatch.setenv("AGORA_FLAG_OUTSIDE_TESTERS", "1")
    providers.set_providers()
    compliance.set_config()
    yield
    providers.set_providers()
    compliance.set_config()


def test_accepted_finding_is_paid_through_escrow(client, db, make_user, monkeypatch):
    from agora.modules.escrow import providers
    from agora.modules.integrations import api as integ
    from agora.modules.payments.providers import get_provider

    owner, arbiter, tester, rando = (make_user(n) for n in ("Owner", "Arb", "Tester", "Rando"))
    ho, ht = auth(owner), auth(tester)
    # the tester's evidence is a paper in the programme's field (imported works are the external-data seam)
    monkeypatch.setattr(integ, "works_for", lambda db, uid: [
        {"title": "Stoichiometry errors", "abstract": "", "doi": "10.1/chem", "year": 2024,
         "topics": [{"name": "stoichiometry", "field": "chemistry"}], "coauthor_keys": []}] if uid == tester.id else [])
    gid = client.post("/v1/groups", json={"name": "ModelCo"}, headers=ho).json()["id"]
    base = "/v1/outsidetesters/programmes"
    r = client.post(base, json={**PROG, "owner_group_id": gid, "arbiter_id": arbiter.id}, headers=ho)
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert client.post(f"{base}/{pid}/enroll", json={"agree_to_rules": True}, headers=auth(rando)).status_code == 403  # no evidence
    e = client.post(f"{base}/{pid}/enroll", json={"agree_to_rules": True}, headers=ht)
    assert e.status_code == 200, e.text
    assert client.post(f"{base}/{pid}/enrollments/{e.json()['id']}/vet", json={"approve": True}, headers=ht).status_code in (403, 404)
    assert client.post(f"{base}/{pid}/enrollments/{e.json()['id']}/vet", json={"approve": True}, headers=ho).status_code == 200
    f = client.post(f"{base}/{pid}/findings", json=FINDING, headers=ht)
    assert f.status_code == 200 and f.json()["seal_id"] and f.json()["status"] == "submitted", f.text
    fid = f.json()["id"]
    assert client.post(f"{base}/{pid}/findings/{fid}/triage", json={"decision": "accept"}, headers=ht).status_code in (403, 404)
    acc = client.post(f"{base}/{pid}/findings/{fid}/triage", json={"decision": "accept"}, headers=ho).json()
    assert acc["status"] == "accepted" and acc["payout_minor"] == 10_000 and acc["deal_id"], acc

    # the bounty is a real draft escrow deal for exactly the table amount, tester as seller, programme arbiter nominated
    deal = f"/v1/escrow/deals/{acc['deal_id']}"
    d = client.get(deal, headers=ht)
    assert d.status_code == 200, d.text
    d = d.json()
    assert d["seller_id"] == tester.id and d["total_minor"] == 10_000 and d["state"] == "draft"
    assert client.get(deal, headers=auth(rando)).status_code == 404
    card = client.get(f"{deal}/card", headers=auth(arbiter))
    assert card.status_code == 200 and card.json()["your_role"] == "arbiter", card.text

    # owner and tester sign, the owner funds on the card rail, the tester delivers, the owner approves
    assert client.post(f"{deal}/propose", headers=ho).status_code == 200
    assert client.post(f"{deal}/sign", headers=ho).status_code == 200
    r = client.post(f"{deal}/sign", headers=ht)
    assert r.status_code == 200 and r.json()["state"] == "accepted", r.text
    assert client.post(f"{deal}/fund", json={}, headers=ht).status_code in (403, 404)  # the seller cannot fund
    assert client.post(f"{deal}/fund", json={}, headers=ho).status_code == 409  # the nominated arbiter has not accepted
    assert client.post(f"{deal}/arbiter/respond", json={"accept": True}, headers=auth(rando)).status_code in (403, 404)
    assert client.post(f"{deal}/arbiter/respond", json={"accept": True}, headers=auth(arbiter)).status_code == 200
    # the bounty is the owner GROUP's money: no spending without a passed governance vote and a funded group wallet
    assert client.post(f"{deal}/fund", json={}, headers=ho).status_code == 403
    assert client.post(f"{deal}/fund", json={"vote_id": "vote_made_up"}, headers=ho).status_code == 403
    # Kimi C2: a generic `custom` vote never authorises money; the deal's own `escrow_fund` vote does
    custom = client.post(f"/v1/governance/groups/{gid}/proposals", headers=ho,
                         json={"title": "Pay the accepted bounty", "action": "custom", "payload": {"deal_id": acc["deal_id"]}})
    assert custom.status_code == 201, custom.text
    assert client.post(f"/v1/governance/proposals/{custom.json()['id']}/vote", headers=ho,
                       json={"choice": "yes"}).status_code == 201
    assert client.post(f"{deal}/fund", json={"vote_id": custom.json()["id"]}, headers=ho).status_code == 403
    prop = client.post(f"{deal}/funding-vote", headers=ho)
    assert prop.status_code == 201, prop.text
    vote_id = prop.json()["id"]
    assert client.post(f"/v1/governance/proposals/{vote_id}/vote", headers=ht, json={"choice": "yes"}).status_code == 403
    assert client.post(f"/v1/governance/proposals/{vote_id}/vote", headers=ho, json={"choice": "yes"}).status_code == 201
    assert client.get(f"/v1/governance/proposals/{vote_id}", headers=ho).json()["status"] == "passed"
    assert client.post(f"{deal}/fund", json={"vote_id": vote_id}, headers=ho).status_code == 409  # empty group wallet
    wid = client.get(f"/v1/payments/groups/{gid}/wallet", headers=ho).json()["wallet_id"]
    co = client.post(f"/v1/payments/wallets/{wid}/checkout", json={"amount_minor": 12_000}, headers=ho)
    assert co.status_code == 200, co.text
    body, headers = get_provider("fake").make_webhook(co.json()["url"].rsplit("/", 1)[-1])
    assert client.post("/v1/payments/webhooks/fake", content=body, headers=headers).status_code == 200
    r = client.post(f"{deal}/fund", json={"vote_id": vote_id}, headers=ho)
    assert r.status_code == 200 and r.json()["state"] == "funded", r.text
    assert client.post(f"{deal}/fund", json={"vote_id": vote_id}, headers=ho).status_code == 200  # idempotent
    assert client.get(f"/v1/payments/groups/{gid}/wallet", headers=ho).json()["balance_minor"] == 2_000
    mid = d["milestones"][0]["id"]
    assert client.post(f"{deal}/milestones/{mid}/deliver", json={}, headers=ht).status_code == 200
    assert client.post(f"{deal}/milestones/{mid}/approve", headers=ht).status_code in (400, 403, 404, 409)  # not by the seller
    done = client.post(f"{deal}/milestones/{mid}/approve", headers=ho)
    assert done.status_code == 200 and done.json()["state"] == "closed" and done.json()["outcome"] == "released", done.text
    payout = done.json()["milestones"][0]["payout"]
    assert payout["seller_net"] + payout["fee"] == 10_000 and 0 < payout["fee"] < 1_000
    # Kimi C3: the group-wallet deal settles on the internal ledger (seller's wallet + fee pool), never the card partner
    calls = providers.get_card_provider().calls
    assert not [c for c in calls if c[0] in ("release", "refund")]
    from agora.modules.payments import api as payments

    seller_wallet = payments.get_or_create_wallet(db, "user", tester.id, "USD")["wallet_id"]
    assert payments.wallet_balance(db, seller_wallet) == payout["seller_net"]
    badge = client.get(f"{base}/{pid}/badge").json()
    assert tester.id not in str(badge) and "Tester" not in str(badge)  # counts only
