import hashlib
import hmac
import json
import sys
import time
import types

import pytest

from agora.core import events, sideeffects
from agora.core.errors import Conflict, Forbidden
from agora.core.groups import create_group
from agora.modules.escrow import api, providers, service, settlement
from agora.modules.escrow.models import EscrowDeal
from tests.conftest import auth

G1 = "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"
G2 = "02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5"
G3 = "02f9308a019258c31049344f85f89d5229b531c845836f99b08601f113bce036f9"  # default Agora placeholder key


def _fake_module(monkeypatch, name, **funcs):
    mod = types.ModuleType(f"agora.modules.{name}.api")
    for k, v in funcs.items():
        setattr(mod, k, v)
    pkg = sys.modules.get(f"agora.modules.{name}") or types.ModuleType(f"agora.modules.{name}")
    monkeypatch.setitem(sys.modules, f"agora.modules.{name}", pkg)
    monkeypatch.setitem(sys.modules, f"agora.modules.{name}.api", mod)
    monkeypatch.setattr(pkg, "api", mod, raising=False)
    return mod


def _no_governance():
    raise ImportError("governance missing")


def _accepted(db, buyer, seller, rail="card", amounts=(1000,), **kw):
    cur = "BTC" if rail == "crypto" else "USD"
    ms = [{"amount_minor": a, **kw} for a in amounts]
    did = api.create_deal(db, buyer.id, seller.id, "deal", ms, rail=rail, currency=cur)["id"]
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, seller.id)
    return did


def _crypto_funded(db, buyer, seller, amounts=(100_000,)):
    did = _accepted(db, buyer, seller, "crypto", amounts)
    service.set_pubkey(db, did, buyer.id, G1)
    deal = service.set_pubkey(db, did, seller.id, G2)
    assert deal.address.startswith("bcrt1q") and deal.descriptor.startswith("wsh(sortedmulti(2,")
    assert deal.agora_key_ref.startswith("kms://")
    service.fund(db, did, buyer.id)
    providers.get_chain_watcher().balances[deal.address] = sum(amounts) - 1
    assert service.check_chain_funding(db, did, buyer.id).state == "accepted"  # underfunded
    providers.get_chain_watcher().balances[deal.address] = sum(amounts)
    assert service.check_chain_funding(db, did, seller.id).state == "funded"
    return did


def test_no_private_key_columns():
    cols = {c.name for c in EscrowDeal.__table__.columns}
    assert not any("priv" in c or "secret" in c or "seed" in c or "xprv" in c for c in cols)


def test_crypto_release_needs_buyer_and_seller(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _crypto_funded(db, buyer, seller)
    ms = service.milestones(db, did)[0]
    service.deliver(db, did, ms.id, seller.id)
    ms = settlement.approve_release(db, did, ms.id, buyer.id)
    assert ms.state == "releasing"
    pid = ms.payout["psbt_id"]
    assert providers.get_psbt_coordinator().signers(pid) == {"buyer"}
    ms = settlement.cosign(db, did, ms.id, seller.id)
    assert ms.state == "released" and ms.payout["signers"] == ["buyer", "seller"]
    assert ms.payout["seller_net"] + ms.payout["fee"] == 100_000
    assert service.get_deal(db, did).state == "closed"


def test_pubkey_rules(db, make_user):
    from agora.core.errors import BadRequest

    buyer, seller = make_user(), make_user()
    did = _accepted(db, buyer, seller, "crypto")
    with pytest.raises(BadRequest):
        service.set_pubkey(db, did, buyer.id, "04" + G1[2:])
    with pytest.raises(BadRequest):
        service.set_pubkey(db, did, buyer.id, G3)  # same as Agora's key
    with pytest.raises(Conflict):
        service.fund(db, did, buyer.id)  # no address yet


def test_crypto_dispute_agora_cosigns_with_winner_only(db, make_user, monkeypatch):
    buyer, seller = make_user(), make_user()
    did = _crypto_funded(db, buyer, seller)
    monkeypatch.setattr(settlement, "_governance", _no_governance)  # governance missing -> local fallback
    out = settlement.open_dispute(db, did, buyer.id, "Never delivered")
    assert out["via"] == "local" and service.get_deal(db, did).state == "disputed"
    events.publish(db, "governance.dispute_resolved", {"dispute_id": out["dispute_id"], "subject_kind": "escrow_deal",
                                                       "subject_id": did,
                                                       "resolution": {"buyer_bps": 7_000, "seller_bps": 3_000}})
    ms = service.milestones(db, did)[0]
    assert ms.state == "releasing" and ms.payout["outcome"] == "dispute_buyer_wins"
    pid = ms.payout["psbt_id"]
    coord = providers.get_psbt_coordinator()
    assert coord.signers(pid) == {"agora"}
    with pytest.raises(PermissionError):
        coord.finalize(pid)  # Agora's signature alone moves nothing
    with pytest.raises(Forbidden):
        settlement.cosign(db, did, ms.id, seller.id)  # loser's key is not part of this spend
    ms = settlement.cosign(db, did, ms.id, buyer.id)
    assert ms.state == "split" and ms.payout["buyer_refund"] == 70_000
    assert ms.payout["buyer_refund"] + ms.payout["seller_net"] + ms.payout["fee"] == 100_000
    assert service.get_deal(db, did).state == "closed"


def test_card_dispute_via_governance_full_refund(db, make_user, monkeypatch):
    buyer, seller = make_user(), make_user()
    calls = []

    def open_dispute(db, opened_by, subject_kind, subject_id, parties, statement, money=False):
        calls.append((opened_by, subject_kind, subject_id, tuple(parties)))
        return {"id": "gov_d1"}

    _fake_module(monkeypatch, "governance", open_dispute=open_dispute)
    did = _accepted(db, buyer, seller, amounts=(600, 401))
    deal = service.get_deal(db, did)
    service.fund(db, did, buyer.id)
    service.mark_funded(db, deal, "card")
    m1 = service.milestones(db, did)[0]
    service.deliver(db, did, m1.id, seller.id)
    settlement.approve_release(db, did, m1.id, buyer.id)
    out = settlement.open_dispute(db, did, seller.id, "Buyer stopped replying")
    assert out == {"deal_id": did, "dispute_id": "gov_d1", "via": "governance", "state": "disputed"}
    assert calls == [(seller.id, "escrow_deal", did, (buyer.id, seller.id))]
    payload = {"dispute_id": "gov_d1", "subject_kind": "escrow_deal", "subject_id": did,
               "resolution": {"buyer_bps": 10_000, "seller_bps": 0}}
    events.publish(db, "governance.dispute_resolved", payload)
    events.publish(db, "governance.dispute_resolved", payload)  # idempotent
    sideeffects.drain(db)  # card payouts run after commit (outbox)
    m1, m2 = service.milestones(db, did)
    assert m1.state == "released" and m2.state == "refunded" and m2.payout["buyer_refund"] == 401
    refunds = [c for c in providers.get_card_provider().calls if c[0] == "refund"]
    assert len(refunds) == 1
    deal = service.get_deal(db, did)
    assert deal.state == "closed" and deal.outcome == "refunded"


def test_local_dispute_mediator_flow(client, make_user, db, monkeypatch):
    monkeypatch.setattr(settlement, "_governance", _no_governance)
    buyer, seller, mediator, mod = make_user(), make_user(), make_user(), make_user()
    did = _accepted(db, buyer, seller)
    service.mark_funded(db, service.get_deal(db, did), "card")
    db.commit()
    r = client.post(f"/v1/escrow/deals/{did}/dispute", json={"statement": "late"}, headers=auth(buyer))
    dispute_id = r.json()["dispute_id"]
    url = f"/v1/escrow/disputes/{dispute_id}"
    assert client.post(f"{url}/mediator", json={"mediator_id": mediator.id}, headers=auth(buyer)).status_code == 403
    assert client.post(f"{url}/mediator", json={"mediator_id": mediator.id},
                       headers=auth(mod, "moderator")).status_code == 200
    res = {"buyer_bps": 5_000, "seller_bps": 5_000}
    assert client.post(f"{url}/resolve", json=res, headers=auth(seller)).status_code == 403
    r = client.post(f"{url}/resolve", json=res, headers=auth(mediator))
    assert r.status_code == 200 and r.json()["state"] == "closed" and r.json()["outcome"] == "split"


def test_dispute_requires_funding(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _accepted(db, buyer, seller)
    with pytest.raises(Conflict):
        settlement.open_dispute(db, did, buyer.id, "x")


def test_seal_condition(db, make_user, monkeypatch):
    buyer, seller = make_user(), make_user()
    state = {"released": False}
    _fake_module(monkeypatch, "seal", get_seal=lambda db, sid: {"id": sid},
                 is_released=lambda db, sid: state["released"],
                 verify_payload=lambda db, sid, payload: payload == b"secret")
    did = _accepted(db, buyer, seller, condition="seal_unsealed", params={"seal_id": "seal_1"})
    service.mark_funded(db, service.get_deal(db, did), "card")
    ms = service.milestones(db, did)[0]
    service.deliver(db, did, ms.id, seller.id, seal_id="seal_1")
    with pytest.raises(Conflict):
        settlement.approve_release(db, did, ms.id, buyer.id)
    assert settlement.verify_delivery_payload(db, did, ms.id, buyer.id, b"secret")
    state["released"] = True
    assert settlement.approve_release(db, did, ms.id, buyer.id).state == "releasing"
    sideeffects.drain(db)  # card payouts run after commit (outbox)
    assert service.milestones(db, did)[0].state == "released"


def test_deadline_condition(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _accepted(db, buyer, seller, condition="deadline", deadline="2020-01-01T00:00:00+00:00")
    service.mark_funded(db, service.get_deal(db, did), "card")
    with pytest.raises(Conflict):
        service.deliver(db, did, service.milestones(db, did)[0].id, seller.id)


def _passed_funding_vote(db, did, voters):
    """Kimi C2: the real governance module, an `escrow_fund` vote on the deal's exact terms, everyone votes yes."""
    from agora.modules.escrow import fundingvote
    from agora.modules.governance import api as gov
    from agora.modules.governance import service as gov_service

    prop = fundingvote.propose_vote(db, did, voters[0].id)
    for v in voters:
        gov_service.cast_vote(db, prop["id"], v.id, "yes")
    assert gov.vote_result(db, prop["id"])["passed"]
    return prop["id"]


def test_group_funded_deal_needs_vote(db, make_user, monkeypatch):
    from agora.modules.payments import api as payments

    admin, member, seller = make_user(), make_user(), make_user()
    group = create_group(db, "Lab", admin.id, [member.id])
    with pytest.raises(Forbidden):
        api.create_deal(db, member.id, seller.id, "t", [{"amount_minor": 10}], buyer_group_id=group.id)
    did = api.create_deal(db, admin.id, seller.id, "Dataset", [{"amount_minor": 5_000}], buyer_group_id=group.id,
                          purpose="dataset")["id"]
    service.propose(db, did, admin.id)
    service.sign(db, did, admin.id)
    service.sign(db, did, seller.id)
    wallet = payments.get_or_create_wallet(db, "group", group.id, "USD")["wallet_id"]
    payments.credit_wallet(db, wallet, 6_000, "top up", "topup-lab")
    with pytest.raises(Forbidden):
        service.fund(db, did, admin.id)
    with pytest.raises(Forbidden):
        service.fund(db, did, admin.id, vote_id="vote_bad")
    vote = _passed_funding_vote(db, did, [admin, member])
    out = service.fund(db, did, admin.id, vote_id=vote)
    service.fund(db, did, admin.id, vote_id=vote)
    assert out["state"] == "funded" and payments.wallet_balance(db, wallet) == 1_000  # charged once
    from agora.modules.escrow import walletrail

    assert walletrail.balance(db, service.get_deal(db, did)) == 5_000  # held by the deal's own escrow wallet


def test_stripe_adapter_with_recording_transport():
    """Direct charge on the SELLER's connected account; release = payout from the seller's own balance."""
    sent = []

    def transport(method, url, form, headers):
        sent.append((method, url, form, headers))
        return {"id": "pi_1", "client_secret": "cs", "status": "requires_payment_method"}

    s = providers.StripeConnectEscrow(transport, webhook_secret="whsec_test")
    with pytest.raises(ValueError):
        s.create_hold("deal_1", 1000, "EUR", "k0")  # no connected account: never a platform charge
    hold = s.create_hold("deal_1", 1000, "EUR", "k1", seller_account="acct_1")
    assert hold["ref"] == "pi_1"
    rel = s.release("pi_1", "acct_1", 1000, 30, "k2", currency="EUR")
    s.refund("pi_1", 1000, "k3", seller_account="acct_1")
    assert [u.rsplit("/", 1)[1] for _, u, _, _ in sent] == ["payment_intents", "payouts", "refunds"]
    assert all(h["Stripe-Account"] == "acct_1" for _, _, _, h in sent)  # every call is ON the seller's account
    assert not any(k in f for _, _, f, _ in sent for k in ("transfer_group", "application_fee_amount",
                                                            "transfer_data[destination]", "destination"))
    assert sent[0][2]["currency"] == "eur" and sent[0][3]["Idempotency-Key"] == "k1"
    assert sent[1][2]["amount"] == 1000 and rel["fee_to_invoice"] == 30  # fee invoiced separately
    body = json.dumps({"type": "payment_intent.succeeded", "account": "acct_1",
                       "data": {"object": {"id": "pi_1", "object": "payment_intent",
                                           "metadata": {"deal_id": "deal_1"}}}}).encode()
    ts = int(time.time())
    sig = hmac.new(b"whsec_test", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    evt = s.parse_webhook(body, f"t={ts},v1={sig}")
    assert (evt["type"], evt["hold_ref"], evt["deal_id"], evt["account"]) == ("funded", "pi_1", "deal_1", "acct_1")
    with pytest.raises(ValueError):
        s.parse_webhook(body, f"t={ts},v1=bad")
    old = ts - 3600
    stale = hmac.new(b"whsec_test", f"{old}.".encode() + body, hashlib.sha256).hexdigest()
    with pytest.raises(ValueError):  # replayed old event
        s.parse_webhook(body, f"t={old},v1={stale}")


def test_card_deal_seller_onboarding_and_account_ready(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _accepted(db, buyer, seller)
    with pytest.raises(Forbidden):
        service.onboard_seller(db, did, buyer.id, "CA", "https://a.example/r", "https://a.example/f")
    out = service.onboard_seller(db, did, seller.id, "CA", "https://a.example/r", "https://a.example/f")
    assert out["account"].startswith("acct_") and service.get_deal(db, did).seller_account == out["account"]
    did2 = _accepted(db, buyer, seller)
    assert service.onboard_seller(db, did2, seller.id, "CA", "https://a.example/r",
                                  "https://a.example/f")["account"] == out["account"]  # reused
    prov = providers.get_card_provider()
    body = json.dumps({"type": "account_ready", "account": out["account"]}).encode()
    prov.parse_webhook = lambda b, sig: {"type": "account_ready", "account": out["account"], "hold_ref": None}
    assert service.card_webhook(db, body, "x") == {"account": out["account"], "deals": 2}
    assert service.get_deal(db, did).kyc_cleared


def test_real_governance_dispute_then_staff_split(client, make_user, db):
    """Integration with the real governance module: its resolution is text, so staff apply the split."""
    buyer, seller, mod = make_user(), make_user(), make_user()
    did = _accepted(db, buyer, seller)
    service.mark_funded(db, service.get_deal(db, did), "card")
    out = settlement.open_dispute(db, did, buyer.id, "Late and incomplete")
    assert out["via"] == "governance" and out["dispute_id"]
    events.publish(db, "governance.dispute_resolved", {"dispute_id": out["dispute_id"], "resolved": True,
                                                       "outcome": "mediation", "subject_kind": "escrow_deal",
                                                       "subject_id": did})
    assert service.get_deal(db, did).state == "disputed"
    db.commit()
    url = f"/v1/escrow/disputes/{out['dispute_id']}/apply-split"
    split = {"buyer_bps": 2_500, "seller_bps": 7_500}
    assert client.post(url, json=split, headers=auth(buyer)).status_code == 403
    r = client.post(url, json=split, headers=auth(mod, "moderator"))
    assert r.status_code == 200 and r.json()["state"] == "closed"
    assert api.deal_status(db, did)["milestones"][0]["payout"]["buyer_refund"] == 250


def test_handler_ignores_other_subjects_and_parses_json(db, make_user, monkeypatch):
    monkeypatch.setattr(settlement, "_governance", _no_governance)
    buyer, seller = make_user(), make_user()
    did = _accepted(db, buyer, seller)
    service.mark_funded(db, service.get_deal(db, did), "card")
    dispute_id = settlement.open_dispute(db, did, buyer.id, "x")["dispute_id"]
    events.publish(db, "governance.dispute_resolved", {"dispute_id": dispute_id, "subject_kind": "paper",
                                                       "resolution": {"buyer_bps": 0, "seller_bps": 10_000}})
    assert service.get_deal(db, did).state == "disputed"
    events.publish(db, "governance.dispute_resolved", {"dispute_id": dispute_id, "subject_kind": "escrow_deal",
                                                       "resolution": '{"buyer_bps": 0, "seller_bps": 10000}'})
    sideeffects.drain(db)  # card payouts run after commit (outbox)
    assert service.get_deal(db, did).state == "closed"


def test_group_funding_with_real_payments_module(db, make_user):
    """Uses the real payments wallet ledger and real governance; insufficient balance refuses funding."""
    from agora.modules.payments import api as payments

    admin, seller = make_user(), make_user()
    group = create_group(db, "Lab2", admin.id)
    did = api.create_deal(db, admin.id, seller.id, "t", [{"amount_minor": 700}], buyer_group_id=group.id)["id"]
    service.propose(db, did, admin.id)
    service.sign(db, did, admin.id)
    service.sign(db, did, seller.id)
    vote = _passed_funding_vote(db, did, [admin])
    with pytest.raises(Conflict):
        service.fund(db, did, admin.id, vote_id=vote)
    wallet = payments.get_or_create_wallet(db, "group", group.id, "USD")["wallet_id"]
    payments.credit_wallet(db, wallet, 1_000, "top up", "topup-1")
    assert service.fund(db, did, admin.id, vote_id=vote)["state"] == "funded"
    assert payments.wallet_balance(db, wallet) == 300
