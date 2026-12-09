"""Deal Card, named arbiter (conflict check, acceptance, three outcomes only), arbiter-key multisig, agents."""
import sys
import types

import pytest

from agora.core import sideeffects
from agora.core.errors import BadRequest, Conflict, Forbidden, NotFound
from agora.core.groups import create_group
from agora.modules.escrow import api, compliance, dealcard, providers, service, settlement
from tests.conftest import auth

G1 = "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"
G2 = "02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5"
G3 = "02f9308a019258c31049344f85f89d5229b531c845836f99b08601f113bce036f9"
CARD = {"deliverable": "Second opinion on the stats plan", "check": {"kind": "buyer_accepts"},
        "licence": {"terms": "internal research use", "ipregistry_record_ids": ["rec_missing"]},
        "review_window_hours": 24}


@pytest.fixture(autouse=True)
def _production_config():
    compliance.set_config()  # legacy Agora-key mode OFF, as in production
    yield


def _deal(db, buyer, seller, arbiter, rail="card", amounts=(1000,), accept=True, **kw):
    cur = "BTC" if rail == "crypto" else "USD"
    ms = [{"amount_minor": a, **kw} for a in amounts]
    did = api.create_deal(db, buyer.id, seller.id, "deal", ms, rail=rail, currency=cur, card=CARD,
                          arbiter_id=arbiter.id if arbiter else None)["id"]
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, seller.id)
    if arbiter and accept:
        api.arbiter_respond(db, did, arbiter.id, True, pubkey=G3 if rail == "crypto" else None)
    return did


def _funded_card(db, buyer, seller, arbiter, **kw):
    did = _deal(db, buyer, seller, arbiter, **kw)
    api.fund(db, did, buyer.id)
    api.mark_funded(db, did)
    return did


def test_card_route_complete_and_private(client, db, make_user):
    buyer, seller, arb, outsider = make_user(), make_user(), make_user(), make_user()
    did = _deal(db, buyer, seller, arb)
    db.commit()
    r = client.get(f"/v1/escrow/deals/{did}/card", headers=auth(buyer))
    assert r.status_code == 200, r.text
    c = r.json()
    for key in ("parties", "deliverable", "check", "price", "milestones", "licence", "arbiter", "release_rules",
                "payment"):
        assert c[key] is not None, key
    assert c["arbiter"]["status"] == "accepted" and set(c["arbiter"]["powers"]) == dealcard.ARBITER_OUTCOMES
    assert c["licence"]["records"][0] == {"record_id": "rec_missing", "found": False, "title": None,
                                          "license": None, "sha256": None}
    assert "Payment on acceptance" in c["payment"]["label"] and "not escrow" in c["payment"]["label"]
    assert c["release_rules"]["review_window_hours"] == 24
    assert client.get(f"/v1/escrow/deals/{did}/card", headers=auth(arb)).json()["your_role"] == "arbiter"
    assert client.get(f"/v1/escrow/deals/{did}/card", headers=auth(outsider)).status_code == 404


def test_arbiter_conflicts(db, make_user, monkeypatch):
    buyer, seller, arb = make_user(), make_user(), make_user()
    did = api.create_deal(db, buyer.id, seller.id, "d", [{"amount_minor": 100}])["id"]
    with pytest.raises(BadRequest):
        api.nominate_arbiter(db, did, buyer.id, seller.id)  # a party
    create_group(db, "lab", seller.id, member_ids=[arb.id])
    assert "shares a group with a party" in api.arbiter_conflicts(db, did, arb.id)
    with pytest.raises(BadRequest):
        api.nominate_arbiter(db, did, buyer.id, arb.id)
    other = make_user()
    mod = types.ModuleType("agora.modules.integrations.api")
    mod.coauthor_keys = lambda db, uid: {"orcid:x"} if uid in (other.id, buyer.id) else set()
    monkeypatch.setitem(sys.modules, "agora.modules.integrations.api", mod)
    import agora.modules.integrations as pkg
    monkeypatch.setattr(pkg, "api", mod, raising=False)
    assert "shares co-authors with a party" in api.arbiter_conflicts(db, did, other.id)


def test_arbiter_must_accept_before_funding(db, make_user):
    buyer, seller, arb = make_user(), make_user(), make_user()
    did = _deal(db, buyer, seller, arb, accept=False)
    with pytest.raises(Conflict):
        api.fund(db, did, buyer.id)
    with pytest.raises(NotFound):
        api.arbiter_respond(db, did, make_user().id, True)  # only the named arbiter
    api.arbiter_respond(db, did, arb.id, True)
    assert api.fund(db, did, buyer.id)["state"] == "accepted"


def test_nominating_resets_signatures(db, make_user):
    buyer, seller, arb = make_user(), make_user(), make_user()
    did = api.create_deal(db, buyer.id, seller.id, "d", [{"amount_minor": 100}])["id"]
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    api.nominate_arbiter(db, did, seller.id, arb.id)
    assert api.deal_status(db, did)["buyer_signed"] is False


@pytest.mark.parametrize("outcome,bps,refund,seller_gross", [
    ("pay_seller", None, 0, 1000), ("refund_buyer", None, 1000, 0), ("split", 2500, 250, 750)])
def test_arbiter_three_outcomes_card(db, make_user, outcome, bps, refund, seller_gross):
    buyer, seller, arb = make_user(), make_user(), make_user()
    did = _funded_card(db, buyer, seller, arb)
    out = settlement.open_dispute(db, did, buyer.id, "not as described")
    assert out["via"] == "arbiter"
    api.arbiter_decide(db, did, arb.id, outcome, bps)
    sideeffects.drain(db)  # card payouts run after commit (outbox)
    ms = service.milestones(db, did)[0]
    assert ms.payout["buyer_refund"] == refund
    assert ms.payout["seller_net"] + ms.payout["fee"] == seller_gross
    deal = service.get_deal(db, did)
    assert deal.state == "closed"
    # every partner call goes back to the buyer's payment (refund on the hold) or to the seller's account
    for op, res in providers.get_card_provider().calls:
        if op == "release":
            assert res["to"] == f"seller:{seller.id}"
        elif op == "refund":
            assert res["hold_ref"] == deal.hold_ref


def test_arbiter_cannot_do_anything_else(db, make_user, client):
    buyer, seller, arb = make_user(), make_user(), make_user()
    did = _funded_card(db, buyer, seller, arb)
    for bad in ("pay_arbiter", "transfer", "pay_agora", "", "PAY_SELLER"):
        with pytest.raises(BadRequest):
            dealcard.outcome_to_bps(bad)
    with pytest.raises(Conflict):
        api.arbiter_decide(db, did, arb.id, "pay_seller")  # not disputed yet
    settlement.open_dispute(db, did, seller.id, "buyer silent")
    with pytest.raises(NotFound):
        api.arbiter_decide(db, did, buyer.id, "refund_buyer")  # parties are not the arbiter
    with pytest.raises(BadRequest):
        api.arbiter_decide(db, did, arb.id, "split", 10_001)
    db.commit()
    url = f"/v1/escrow/deals/{did}/arbiter/decide"
    r = client.post(url, json={"outcome": "pay_seller", "destination": "acct_evil"}, headers=auth(arb))
    assert r.status_code == 422  # no field can name a destination
    assert client.post(url, json={"outcome": "send_to", "buyer_bps": 0}, headers=auth(arb)).status_code == 422
    assert client.post(url, json={"outcome": "split", "buyer_bps": 5000}, headers=auth(arb)).status_code == 200


def test_crypto_arbiter_key_mode_agora_holds_no_key(db, make_user):
    buyer, seller, arb = make_user(), make_user(), make_user()
    did = _deal(db, buyer, seller, arb, rail="crypto", amounts=(100_000,))
    deal = service.get_deal(db, did)
    assert deal.meta["key_mode"] == "arbiter" and deal.agora_pubkey is None and deal.agora_key_ref is None
    service.set_pubkey(db, did, buyer.id, G1)
    deal = service.set_pubkey(db, did, seller.id, G2)
    assert deal.address and G3 in deal.witness_script  # arbiter's key is the third key
    api.fund(db, did, buyer.id)
    providers.get_chain_watcher().balances[deal.address] = 100_000
    service.check_chain_funding(db, did, buyer.id)
    settlement.open_dispute(db, did, buyer.id, "bad data")
    api.arbiter_decide(db, did, arb.id, "refund_buyer")
    ms = service.milestones(db, did)[0]
    pid = ms.payout["psbt_id"]
    coord = providers.get_psbt_coordinator()
    assert coord.signers(pid) == set()  # Agora signs nothing
    assert set(coord.psbts[pid]["outputs"]) <= {"buyer", "seller", "agora_fee"}
    coord.add_signature(pid, "agora")
    assert not providers.can_spend({"agora", "buyer"}, "arbiter")
    with pytest.raises(Forbidden):
        settlement.cosign(db, did, ms.id, seller.id)
    settlement.cosign(db, did, ms.id, arb.id)
    ms = settlement.cosign(db, did, ms.id, buyer.id)
    assert ms.state == "refunded" and service.get_deal(db, did).state == "closed"


def test_crypto_without_arbiter_has_no_address_when_legacy_off(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _deal(db, buyer, seller, None, rail="crypto", amounts=(100_000,))
    service.set_pubkey(db, did, buyer.id, G1)
    assert service.set_pubkey(db, did, seller.id, G2).address is None
    with pytest.raises(Conflict):
        api.fund(db, did, buyer.id)


def test_no_arbiter_falls_back_to_governance_ladder(db, make_user, monkeypatch):
    buyer, seller = make_user(), make_user()
    did = _funded_card(db, buyer, seller, None)

    def _none():
        raise ImportError

    monkeypatch.setattr(settlement, "_governance", _none)
    out = settlement.open_dispute(db, did, buyer.id, "x")
    assert out["via"] == "local"
    settlement.apply_resolution(db, out["dispute_id"], settlement.parse_resolution('{"buyer_bps": 10000, '
                                                                                   '"seller_bps": 0}'))
    assert service.get_deal(db, did).outcome == "refunded"


def test_agent_initiated_deal_needs_passport(db, make_user, monkeypatch):
    buyer, seller = make_user(), make_user()
    ms = [{"amount_minor": 500}]
    monkeypatch.setitem(sys.modules, "agora.modules.passport.api", None)
    with pytest.raises(Forbidden):
        api.create_deal(db, buyer.id, seller.id, "d", ms, agent_id=buyer.id)
    mod = types.ModuleType("agora.modules.passport.api")
    mod.authorize_spend = lambda db, agent, amount, purpose, counterparty: {"allowed": amount <= 1000}
    monkeypatch.setitem(sys.modules, "agora.modules.passport.api", mod)
    import agora.modules.passport as pkg
    monkeypatch.setattr(pkg, "api", mod, raising=False)
    d = api.create_deal(db, buyer.id, seller.id, "d", ms, agent_id=buyer.id)
    assert service.get_deal(db, d["id"]).meta["initiated_by_agent"] == buyer.id
    with pytest.raises(Forbidden):
        api.create_deal(db, buyer.id, seller.id, "d", [{"amount_minor": 5000}], agent_id=buyer.id)


def test_card_terms_fixed_after_proposal(db, make_user):
    buyer, seller = make_user(), make_user()
    did = api.create_deal(db, buyer.id, seller.id, "d", [{"amount_minor": 100}], card=CARD)["id"]
    dealcard.update_card(db, did, seller.id, {"deliverable": "v2"})
    assert service.get_deal(db, did).meta["card"]["deliverable"] == "v2"
    service.propose(db, did, buyer.id)
    with pytest.raises(Conflict):
        dealcard.update_card(db, did, seller.id, {"deliverable": "v3"})
    with pytest.raises(BadRequest):
        dealcard.normalize_card({"secret_field": 1})


def test_arbiter_draw_and_evidence_pack(db, make_user, monkeypatch):
    from agora.modules.escrow import arbiterdraw

    buyer, seller = make_user(), make_user()
    experts = [make_user() for _ in range(4)]
    mod = types.ModuleType("agora.modules.matching.api")
    mod.search_people = lambda db, text, exclude_user_ids=(), limit=20: [{"user_id": e.id, "score": 1.0}
                                                                         for e in experts]
    mod.fields_of = lambda db, uid: set()
    monkeypatch.setitem(sys.modules, "agora.modules.matching.api", mod)
    import agora.modules.matching as pkg
    monkeypatch.setattr(pkg, "api", mod, raising=False)
    create_group(db, "tied", buyer.id, member_ids=[experts[0].id])
    did = api.create_deal(db, buyer.id, seller.id, "d", [{"amount_minor": 100}], card=CARD)["id"]
    cands = arbiterdraw.propose_candidates(db, did, buyer.id)
    assert experts[0].id not in cands and len(cands) == 3
    arbiterdraw.strike(db, did, buyer.id, cands[0])
    with pytest.raises(Conflict):
        arbiterdraw.strike(db, did, buyer.id, cands[1])
    out = arbiterdraw.strike(db, did, seller.id, cands[1])
    assert out["remaining"] == [cands[2]]
    assert api.deal_status(db, did)["arbiter"] == {"user_id": cands[2], "status": "nominated"}
    pack = arbiterdraw.evidence_pack(db, did, buyer.id)
    assert pack["deal_card"]["deal_id"] == did and any(a["action"] == "arbiter_nominated" for a in pack["audit_trail"])
