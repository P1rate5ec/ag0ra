"""Kimi audit C2, C3, C4, H11 and reproductions #2/#3/#4, converted to assert the FIXED invariants."""
import json

import pytest

from agora.core import sideeffects
from agora.core.errors import Conflict, Forbidden
from agora.core.groups import create_group
from agora.modules.escrow import api, fundingvote, payout, providers, rules, service, settlement, walletrail
from agora.modules.escrow.models import EscrowPayout
from agora.modules.escrow.stripe_connect import StripeConnectEscrow
from tests.conftest import auth


def _accepted(db, buyer, seller, amounts=(1000,), **kw):
    did = api.create_deal(db, buyer.id, seller.id, "deal", [{"amount_minor": a} for a in amounts], **kw)["id"]
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, seller.id)
    return did


def _vote(db, did, voters, choice="yes"):
    from agora.modules.governance import service as gov

    prop = fundingvote.propose_vote(db, did, voters[0].id)
    for v in voters:
        gov.cast_vote(db, prop["id"], v.id, choice)
    return prop["id"]


def _group_deal(db, make_user, amounts=(1000,), topup=10_000):
    from agora.modules.payments import api as payments

    admin, seller = make_user(), make_user()
    group = create_group(db, "Lab", admin.id)
    did = _accepted(db, admin, seller, amounts, buyer_group_id=group.id)
    gw = payments.get_or_create_wallet(db, "group", group.id, "USD")["wallet_id"]
    payments.credit_wallet(db, gw, topup, "top up", f"topup-{did}")
    return admin, seller, group, did, gw


def _bal(db, kind, owner):
    from agora.modules.payments import api as payments

    w = payments.get_or_create_wallet(db, kind, owner, "USD")["wallet_id"]
    return payments.wallet_balance(db, w)


# --- C2: a vote funds one deal, on exact terms ------------------------------------------------------------------
def test_c2_only_a_matching_escrow_fund_vote_funds(db, make_user):
    from agora.modules.governance import api as gov
    from agora.modules.governance import service as gov_service
    from agora.modules.governance.models import GovProposal

    admin, seller, group, did, _gw = _group_deal(db, make_user)
    other = _accepted(db, admin, seller, (1000,), buyer_group_id=group.id)
    # charter / admission / custom votes never move money, even when passed
    for action, payload in (("custom", {"deal_id": did}), ("change_charter", {"template": "standard"})):
        p = gov.propose(db, group.id, admin.id, action, payload, "x")
        gov_service.cast_vote(db, p["id"], admin.id, "yes")
        assert gov.vote_result(db, p["id"])["passed"]
        with pytest.raises(Forbidden):
            service.fund(db, did, admin.id, vote_id=p["id"])
    # a pending (open) vote and a failed vote do not fund
    member = make_user()
    from agora.core.groups import add_member

    add_member(db, group.id, member.id)
    pending = fundingvote.propose_vote(db, did, admin.id)["id"]
    with pytest.raises(Forbidden):
        service.fund(db, did, admin.id, vote_id=pending)
    failed = _vote(db, did, [admin, member], "no")
    with pytest.raises(Forbidden):
        service.fund(db, did, admin.id, vote_id=failed)
    vote = _vote(db, did, [admin, member])
    # the vote for `did` cannot fund `other` (another deal, same group, same amount)
    with pytest.raises(Forbidden):
        service.fund(db, other, admin.id, vote_id=vote)
    # altered terms: the frozen payload no longer equals the deal (amount tampered in the proposal)
    row = db.get(GovProposal, vote)
    row.payload = {**row.payload, "amount_minor": 1}
    db.flush()
    with pytest.raises(Forbidden):
        service.fund(db, did, admin.id, vote_id=vote)
    row.payload = fundingvote.funding_terms(db, service.get_deal(db, did))
    db.flush()
    assert service.fund(db, did, admin.id, vote_id=vote)["state"] == "funded"
    assert service.get_deal(db, did).group_vote_id == vote


def test_c2_vote_of_another_group_refused(db, make_user):
    admin, seller, _group, did, _gw = _group_deal(db, make_user)
    admin2 = make_user()
    g2 = create_group(db, "Other", admin2.id)
    did2 = _accepted(db, admin2, seller, (1000,), buyer_group_id=g2.id)
    vote2 = _vote(db, did2, [admin2])
    with pytest.raises(Forbidden):
        service.fund(db, did, admin.id, vote_id=vote2)


def test_c2_vote_is_single_use(db, make_user):
    admin, seller, group, did, _gw = _group_deal(db, make_user)
    vote = _vote(db, did, [admin])
    service.fund(db, did, admin.id, vote_id=vote)
    did2 = _accepted(db, admin, seller, (1000,), buyer_group_id=group.id)
    with pytest.raises(Forbidden):
        service.fund(db, did2, admin.id, vote_id=vote)


# --- repro #2: caller idempotency key reused across deals ---------------------------------------------------
def test_repro2_client_key_reuse_does_not_cross_deals(db, make_user):
    buyer, seller = make_user(), make_user()
    d1, d2 = _accepted(db, buyer, seller), _accepted(db, buyer, seller)
    service.fund(db, d1, buyer.id, idem_key="reuse-me")
    service.fund(db, d2, buyer.id, idem_key="reuse-me")
    holds = [c for c in providers.get_card_provider().calls if c[0] == "create_hold"]
    assert len(holds) == 2 and {h[1]["deal_id"] for h in holds} == {d1, d2}
    assert service.get_deal(db, d1).hold_ref != service.get_deal(db, d2).hold_ref
    assert set(providers.get_card_provider()._done) == {f"fund:{d1}", f"fund:{d2}"}  # server keys only


# --- C3 / repro #3: group-wallet deals settle on the ledger, never at the card partner ------------------------
def test_c3_group_wallet_release_refund_split_on_ledger(db, make_user, monkeypatch):
    monkeypatch.setattr(settlement, "_governance", lambda: (_ for _ in ()).throw(ImportError()))
    admin, seller, group, did, _gw = _group_deal(db, make_user, amounts=(600, 400, 1000))
    service.fund(db, did, admin.id, vote_id=_vote(db, did, [admin]))
    deal = service.get_deal(db, did)
    assert _bal(db, "group", group.id) == 8_000 and walletrail.balance(db, deal) == 2_000
    m1, _m2, _m3 = service.milestones(db, did)
    service.deliver(db, did, m1.id, seller.id)
    settlement.approve_release(db, did, m1.id, admin.id)
    sideeffects.drain(db)
    sideeffects.drain(db)  # a second run posts nothing again
    fee1 = m1.payout["fee"]
    assert service.milestones(db, did)[0].state == "released"
    assert _bal(db, "user", seller.id) == 600 - fee1 and _bal(db, "pool", walletrail.FEE_POOL) == fee1
    assert walletrail.balance(db, deal) == 1_400  # = unsettled milestones 400 + 1000
    # dispute: 25% buyer / 75% seller on the two open milestones
    dispute = settlement.open_dispute(db, did, admin.id, "late")["dispute_id"]
    settlement.apply_resolution(db, dispute, {"buyer_bps": 2_500, "seller_bps": 7_500})
    sideeffects.drain(db)
    ms = service.milestones(db, did)
    assert [m.state for m in ms] == ["released", "split", "split"]
    refunds = sum(m.payout["buyer_refund"] for m in ms[1:])
    fees = fee1 + sum(m.payout["fee"] for m in ms[1:])
    assert _bal(db, "group", group.id) == 8_000 + refunds
    assert _bal(db, "pool", walletrail.FEE_POOL) == fees
    assert _bal(db, "user", seller.id) + fees + refunds == 2_000  # every unit is accounted for
    assert walletrail.balance(db, deal) == 0 and service.get_deal(db, did).state == "closed"
    assert not [c for c in providers.get_card_provider().calls if c[0] in ("release", "refund")]  # no card call


def test_c3_group_wallet_timeout_refund(db, make_user):
    from datetime import timedelta

    from agora.core.ids import utcnow

    admin, _seller, group, did, _gw = _group_deal(db, make_user)
    deal = service.get_deal(db, did)
    deal.meta = {**deal.meta, "card": {**deal.meta["card"], "delivery_deadline": utcnow().isoformat()}}
    service.fund(db, did, admin.id, vote_id=_vote(db, did, [admin]))
    rules.tick(db, utcnow() + timedelta(days=30))
    sideeffects.drain(db)
    assert service.milestones(db, did)[0].state == "refunded"
    assert _bal(db, "group", group.id) == 10_000 and walletrail.balance(db, deal) == 0
    assert not [c for c in providers.get_card_provider().calls if c[0] in ("release", "refund")]


# --- C4 / repro #4: a payout request is not a paid payout ---------------------------------------------------
def test_repro4_stripe_pending_payout_is_pending():
    def transport(method, url, form, headers):
        return {"id": "po_123", "status": "pending"} if "payouts" in url else {"id": "re_1", "status": "pending"}

    prov = StripeConnectEscrow(transport)
    res = prov.release("pi_1", "acct_test", 1000, 30, "key1")
    assert res["status"] == "pending" and res["payout_status"] == "pending"
    assert prov.refund("pi_1", 1000, "k", seller_account="acct_test")["status"] == "pending"


def _card_delivered(db, make_user, amounts=(1000,)):
    buyer, seller = make_user(), make_user()
    did = _accepted(db, buyer, seller, amounts)
    service.fund(db, did, buyer.id)
    api.mark_funded(db, did)
    for m in service.milestones(db, did):
        service.deliver(db, did, m.id, seller.id)
    return buyer, seller, did


def _event(client, typ, row, event_id, **extra):
    fake = providers.get_card_provider()
    raw = json.dumps({"type": typ, "object_id": row.provider_ref, "event_id": event_id, **extra}).encode()
    return client.post("/v1/escrow/webhooks/card", content=raw, headers={"X-Signature": fake.sign(raw)})


def test_c4_pending_payout_then_paid_failed_reversed(client, db, make_user):
    providers.get_card_provider().release_status = "pending"
    buyer, seller, did = _card_delivered(db, make_user)
    mid = service.milestones(db, did)[0].id
    settlement.approve_release(db, did, mid, buyer.id)
    db.commit()  # outbox runs: the partner accepts the payout but has not paid it
    db.expire_all()
    row = db.query(EscrowPayout).filter_by(milestone_id=mid).one()
    assert row.status == "pending" and service.milestones(db, did)[0].state == "releasing"
    assert service.get_deal(db, did).state == "in_progress"  # NOT settled
    # failure -> payout_failed, deal still open; duplicate event changes nothing
    assert _event(client, "release_failed", row, "evt_1").status_code == 200
    assert _event(client, "release_failed", row, "evt_1").json().get("duplicate")
    db.expire_all()
    assert service.milestones(db, did)[0].state == "payout_failed" and service.get_deal(db, did).state == "in_progress"
    # a stale "paid" after the failure is ignored (failed is terminal for that payout)
    _event(client, "released", row, "evt_2")
    db.expire_all()
    assert service.milestones(db, did)[0].state == "payout_failed"
    # retry: a new key; the partner pays it at once this time
    providers.get_card_provider().release_status = "paid"
    r = client.post(f"/v1/escrow/deals/{did}/milestones/{mid}/retry-payout", headers=auth(make_user()))
    assert r.status_code == 404  # outsiders cannot
    r = client.post(f"/v1/escrow/deals/{did}/milestones/{mid}/retry-payout", headers=auth(seller))
    assert r.status_code == 200, r.text
    db.expire_all()
    assert service.milestones(db, did)[0].state == "released" and service.get_deal(db, did).state == "closed"
    keys = [k for k in providers.get_card_provider()._done if k.startswith("release:")]
    assert keys == [f"release:{mid}", f"release:{mid}:retry2"]
    # the bank returns the paid retry later: reversed, the deal is not settled any more
    new = db.query(EscrowPayout).filter_by(milestone_id=mid, status="paid").one()
    assert _event(client, "release_failed", new, "evt_3").status_code == 200
    db.expire_all()
    assert service.milestones(db, did)[0].state == "payout_failed"
    assert service.get_deal(db, did).state == "settling"
    client.post(f"/v1/escrow/deals/{did}/milestones/{mid}/retry-payout", headers=auth(buyer))
    db.expire_all()
    assert service.get_deal(db, did).state == "closed"


def test_c4_webhook_amount_mismatch_held_and_unknown_ref(client, db, make_user):
    providers.get_card_provider().release_status = "pending"
    buyer, _seller, did = _card_delivered(db, make_user)
    mid = service.milestones(db, did)[0].id
    settlement.approve_release(db, did, mid, buyer.id)
    db.commit()
    row = db.query(EscrowPayout).filter_by(milestone_id=mid).one()
    assert _event(client, "released", row, "e1", amount_minor=1).json().get("held")
    db.expire_all()
    assert service.milestones(db, did)[0].state == "releasing"
    fake = providers.get_card_provider()
    raw = json.dumps({"type": "released", "object_id": "po_unknown"}).encode()
    assert client.post("/v1/escrow/webhooks/card", content=raw, headers={"X-Signature": fake.sign(raw)}).status_code == 404
    assert _event(client, "released", row, "e2", amount_minor=row.amount_minor).status_code == 200
    db.expire_all()
    assert service.get_deal(db, did).state == "closed"


def test_c4_poll_confirms_pending_payout(db, make_user):
    from datetime import timedelta

    from agora.core.ids import utcnow

    providers.get_card_provider().release_status = "pending"
    buyer, _seller, did = _card_delivered(db, make_user)
    mid = service.milestones(db, did)[0].id
    settlement.approve_release(db, did, mid, buyer.id)
    sideeffects.drain(db)
    row = db.query(EscrowPayout).filter_by(milestone_id=mid).one()
    assert row.status == "pending"
    providers.get_card_provider().set_status(row.provider_ref, "paid")
    acts = rules.tick(db, utcnow() + timedelta(hours=2))
    assert {"deal_id": did, "milestone_id": mid, "action": "payout_poll"} in acts
    sideeffects.drain(db)
    assert service.milestones(db, did)[0].state == "released" and service.get_deal(db, did).state == "closed"


def test_c4_failed_payout_never_closes_and_is_not_refundable(db, make_user):
    providers.get_card_provider().release_status = "failed"
    buyer, _seller, did = _card_delivered(db, make_user)
    mid = service.milestones(db, did)[0].id
    settlement.approve_release(db, did, mid, buyer.id)
    sideeffects.drain(db)
    assert service.milestones(db, did)[0].state == "payout_failed"
    api.refund_milestone(db, did, mid)  # a release in flight is not turned into a refund
    sideeffects.drain(db)
    assert service.milestones(db, did)[0].state == "payout_failed" and service.get_deal(db, did).state != "closed"
    with pytest.raises(Conflict):
        settlement.approve_release(db, did, mid, buyer.id)


# --- H11: funding webhooks are checked against the deal -----------------------------------------------------
def _funding(client, db, did, **over):
    fake = providers.get_card_provider()
    raw = json.dumps({"type": "funded", "hold_ref": service.get_deal(db, did).hold_ref, **over}).encode()
    return client.post("/v1/escrow/webhooks/card", content=raw, headers={"X-Signature": fake.sign(raw)})


@pytest.mark.parametrize("over", [{"amount_minor": 999}, {"amount_minor": 1001}, {"currency": "EUR"},
                                  {"amount_minor": None}, {"deal_id": "deal_other"}, {"account": "acct_other"}])
def test_h11_mismatched_funding_is_held(client, db, make_user, over):
    buyer, seller = make_user(), make_user()
    did = _accepted(db, buyer, seller)
    service.onboard_seller(db, did, seller.id, "CA", "https://a.example/r", "https://a.example/f")
    service.fund(db, did, buyer.id)
    db.commit()
    r = _funding(client, db, did, **over)
    assert r.status_code == 200 and r.json().get("held"), r.text
    db.expire_all()
    assert service.get_deal(db, did).state == "funding_held"


def test_h11_exact_funding_once_and_staff_review(client, db, make_user):
    buyer, seller, mod = make_user(), make_user(), make_user()
    did = _accepted(db, buyer, seller)
    service.fund(db, did, buyer.id)
    db.commit()
    assert _funding(client, db, did).json()["state"] == "funded"
    assert _funding(client, db, did).json()["state"] == "funded"  # duplicate: no second transition
    from agora.modules.escrow.models import EscrowEvent

    assert db.query(EscrowEvent).filter_by(deal_id=did, action="funded").count() == 1
    # a held deal: staff reject -> the received amount is refunded, the buyer can fund again with a new key
    did2 = _accepted(db, buyer, seller)
    service.fund(db, did2, buyer.id)
    db.commit()
    _funding(client, db, did2, amount_minor=500)
    url = f"/v1/escrow/deals/{did2}/funding-review"
    assert client.post(url, json={"accept": False}, headers=auth(buyer)).status_code == 403
    r = client.post(url, json={"accept": False, "note": "underpaid"}, headers=auth(mod, "moderator"))
    assert r.status_code == 200 and r.json()["state"] == "accepted", r.text
    refunds = [c[1] for c in providers.get_card_provider().calls if c[0] == "refund"]
    assert len(refunds) == 1 and refunds[0]["amount_minor"] == 500
    db.expire_all()
    service.fund(db, did2, buyer.id)
    assert f"fund:{did2}:a2" in providers.get_card_provider()._done
    db.commit()
    assert _funding(client, db, did2).json()["state"] == "funded"
    # staff accept path
    did3 = _accepted(db, buyer, seller)
    service.fund(db, did3, buyer.id)
    db.commit()
    _funding(client, db, did3, amount_minor=1001)
    r = client.post(f"/v1/escrow/deals/{did3}/funding-review", json={"accept": True},
                    headers=auth(mod, "moderator"))
    assert r.status_code == 200 and r.json()["state"] == "funded"


def test_payout_rail_routing(db, make_user):
    admin, _seller, _group, did, _gw = _group_deal(db, make_user)
    service.fund(db, did, admin.id, vote_id=_vote(db, did, [admin]))
    assert payout.rail_of(service.get_deal(db, did)) == "group_wallet"
    b, s = make_user(), make_user()
    assert payout.rail_of(service.get_deal(db, _accepted(db, b, s))) == "card"
