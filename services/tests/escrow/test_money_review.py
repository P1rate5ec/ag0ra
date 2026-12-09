"""Independent review (money lane): legacy group-wallet backfill (#1), payout escalation (#1), crash-safe isolated
payouts (#3), refund of a rejected held funding on the account the money landed on (#5).

Each test asserts the FIXED invariant; the reviewer's probe (tests asserting the bug) is ported as the setup."""
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core import sideeffects
from agora.core.ids import utcnow
from agora.modules.escrow import legacyfund, payout, payoutsend, providers, service, settlement
from agora.modules.escrow.models import EscrowEvent, EscrowMilestone, EscrowPayout
from agora.modules.payments.models import LedgerEntry, LedgerTransaction
from tests.conftest import auth
from tests.escrow.test_kimi_money import _accepted, _bal, _group_deal


def _legacy_funded(db, make_user, amounts=(1000,), extra_charge=False, amount=None):
    """What the code before Kimi C3 did: charge the group wallet to spend:general, mark the deal funded."""
    from agora.modules.payments import api as payments

    admin, seller, group, did, gw = _group_deal(db, make_user, amounts)
    deal = service.get_deal(db, did)
    total = amount or deal.total_minor
    assert payments.charge_wallet(db, gw, total, f"escrow {deal.id}: {deal.title}", f"fund:{deal.id}")
    if extra_charge:
        assert payments.charge_wallet(db, gw, total, f"escrow {deal.id}: {deal.title}", f"fund2:{deal.id}")
    deal.provider = "group_wallet"
    service.record(db, deal, admin.id, "funded", "funded")
    return admin, seller, group, did


def _approve_all(db, did, admin, seller):
    for m in service.milestones(db, did):
        service.deliver(db, did, m.id, seller.id)
        settlement.approve_release(db, did, m.id, admin.id)


def _ledger_balanced(db):
    return sum(int(e.amount_minor) for e in db.scalars(select(LedgerEntry))) == 0


def test_legacy_group_wallet_deal_backfilled_then_settles(db, make_user):
    admin, seller, group, did = _legacy_funded(db, make_user, amounts=(600, 400))
    first = service.milestones(db, did)[0]
    service.deliver(db, did, first.id, seller.id)
    settlement.approve_release(db, did, first.id, admin.id)
    sideeffects.drain(db)
    # before the backfill: stuck (the reviewer's probe)
    assert service.milestones(db, did)[0].state == "releasing" and _bal(db, "user", seller.id) == 0
    dry = legacyfund.backfill(db.connection())
    assert [b["amount_minor"] for b in dry["backfilled"]] == [1000]
    assert db.scalar(select(LedgerTransaction).where(LedgerTransaction.operation == f"escrow_backfill:{did}")) is None
    report = legacyfund.backfill(db.connection(), apply=True)
    assert report["backfilled"][0]["amount_minor"] == 1000 and not report["quarantined"]
    assert legacyfund.backfill(db.connection(), apply=True)["backfilled"] == []  # idempotent
    db.expire_all()
    sideeffects.drain(db)
    second = service.milestones(db, did)[1]
    service.deliver(db, did, second.id, seller.id)
    settlement.approve_release(db, did, second.id, admin.id)
    sideeffects.drain(db)
    states = [m.state for m in service.milestones(db, did)]
    assert states == ["released", "released"], states
    deal = service.get_deal(db, did)
    fees = sum(int(p.fee_minor) for p in db.scalars(select(EscrowPayout).where(EscrowPayout.deal_id == did)))
    assert _bal(db, "user", seller.id) == 1000 - fees and _bal(db, "pool", f"escrow_deal:{did}") == 0
    assert _bal(db, "group", group.id) == 9000 and _ledger_balanced(db)
    assert (deal.meta or {})["legacy_funding"]["status"] == "backfilled"


def test_partly_settled_legacy_deal_backfills_only_the_unsettled_part(db, make_user):
    admin, seller, _group, did = _legacy_funded(db, make_user, amounts=(600, 400))
    m0 = service.milestones(db, did)[0]
    m0.state = "released"  # settled by the old code before the upgrade
    db.flush()
    report = legacyfund.backfill(db.connection(), apply=True)
    assert report["backfilled"][0]["amount_minor"] == 400
    db.expire_all()
    m1 = service.milestones(db, did)[1]
    service.deliver(db, did, m1.id, seller.id)
    settlement.approve_release(db, did, m1.id, admin.id)
    sideeffects.drain(db)
    assert service.milestones(db, did)[1].state == "released" and _bal(db, "pool", f"escrow_deal:{did}") == 0


@pytest.mark.parametrize("kind", ["two_charges", "wrong_amount", "wallet_not_empty"])
def test_ambiguous_legacy_deal_is_quarantined_not_guessed(db, make_user, kind):
    from agora.modules.payments import api as payments

    admin, seller, _group, did = _legacy_funded(db, make_user, extra_charge=kind == "two_charges",
                                               amount=900 if kind == "wrong_amount" else None)
    if kind == "wallet_not_empty":
        dw = payments.get_or_create_wallet(db, "pool", f"escrow_deal:{did}", "USD")["wallet_id"]
        payments.credit_wallet(db, dw, 5, "stray", f"stray-{did}")
    _approve_all(db, did, admin, seller)
    before = db.scalar(select(LedgerTransaction.id).where(LedgerTransaction.operation == f"escrow_backfill:{did}"))
    report = legacyfund.backfill(db.connection(), apply=True)
    assert [q["deal_id"] for q in report["quarantined"]] == [did] and not report["backfilled"]
    db.expire_all()
    assert before is None and db.scalar(
        select(LedgerTransaction.id).where(LedgerTransaction.operation == f"escrow_backfill:{did}")) is None
    deal = service.get_deal(db, did)
    assert deal.meta["legacy_funding"]["status"] == "quarantined" and deal.meta["legacy_funding"]["reasons"]
    assert db.query(EscrowEvent).filter_by(deal_id=did, action="legacy_funding_quarantined").count() == 1
    ms = service.milestones(db, did)[0]
    assert ms.state == "releasing" and ms.payout.get("escalated")
    assert payout.reconcile(db, utcnow() + timedelta(hours=1)) == []  # not re-driven forever
    assert legacyfund.backfill(db.connection(), apply=True)["already_done"][0]["status"] == "quarantined"


def _kill(db, key):
    for se in db.scalars(select(sideeffects.SideEffect).where(sideeffects.SideEffect.key == key,
                                                              sideeffects.SideEffect.status == "pending")):
        se.status = "dead"
    db.flush()


def test_permanently_failing_payout_escalates_after_n_redrives(client, db, make_user):
    admin, seller, _group, did = _legacy_funded(db, make_user)  # never backfilled: every attempt fails
    _approve_all(db, did, admin, seller)
    mid = service.milestones(db, did)[0].id
    key, actions = f"escrow:payout:{mid}", []
    t = utcnow()
    for i in range(payout.MAX_REDRIVES + 2):
        _kill(db, key)  # the outbox gave up (MAX_ATTEMPTS)
        t += timedelta(hours=1)
        db.get(EscrowMilestone, mid).updated_at = t - timedelta(hours=1)
        db.flush()
        actions += [o["action"] for o in payout.reconcile(db, t)]
    assert actions == ["payout_retry"] * payout.MAX_REDRIVES + ["payout_escalated"]
    ms = db.get(EscrowMilestone, mid)
    assert ms.payout["escalated"] and db.query(EscrowEvent).filter_by(deal_id=did, action="payout_escalated").count() == 1
    # staff fix the cause (backfill) and resume through the existing retry-payout route
    legacyfund.backfill(db.connection(), apply=True)
    _kill(db, key)
    db.commit()
    mod = make_user()
    r = client.post(f"/v1/escrow/deals/{did}/milestones/{mid}/retry-payout", headers=auth(mod, "moderator"))
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(EscrowMilestone, mid).state == "released" and _bal(db, "user", seller.id) > 0


# --- #3: crash-safe isolated payouts ---------------------------------------------------------------------------
class NoIdemFake(providers.FakeCardEscrow):
    """A partner past its 24 h idempotency window: every POST creates a NEW payout. `crash_after` raises after the
    partner recorded the payout (the worker died / lost its lease after the partner answered)."""

    def __init__(self, crash_after: int = 0) -> None:
        super().__init__()
        self.crash_after, self.posts = crash_after, []

    def release(self, hold_ref, seller_account, amount_minor, fee_minor, idempotency_key, currency="usd"):
        res = {"ref": f"po_{len(self.posts) + 1}", "status": "paid", "amount_minor": amount_minor, "key": idempotency_key}
        self.posts.append(res)
        if self.crash_after:
            self.crash_after -= 1
            raise RuntimeError("worker crashed after the partner answered")
        return res

    def find_by_key(self, op, idempotency_key, *, hold_ref="", seller_account=None, since=None):
        return next((dict(p) for p in self.posts if p["key"] == idempotency_key), None)


def _card_releasing(db, make_user):
    from tests.escrow.test_audit_payouts import _delivered

    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller)
    mid = service.milestones(db, did)[0].id
    settlement.approve_release(db, did, mid, buyer.id)
    return did, mid


def _run_worker(now=None):
    from agora.core.db import session_factory

    s = session_factory()()
    try:
        out = sideeffects.run_pending(s, now=now)
        s.commit()
        return out
    finally:
        s.close()


def test_crash_after_partner_answered_never_pays_twice(db, make_user):
    fake = NoIdemFake(crash_after=1)
    providers.set_providers(card=fake)
    _did, mid = _card_releasing(db, make_user)
    db.info.pop("agora_sideeffects_pending", None)
    db.commit()  # the worker (not the after-commit hook) runs it
    _run_worker()
    db.expire_all()
    row = db.scalars(select(EscrowPayout).where(EscrowPayout.milestone_id == mid)).one()
    assert row.status == "sending" and row.sent_at is not None  # committed before the call, kept after the crash
    _run_worker(utcnow() + timedelta(hours=2))
    db.expire_all()
    assert len(fake.posts) == 1  # looked up, not re-posted
    row = db.scalars(select(EscrowPayout).where(EscrowPayout.milestone_id == mid)).one()
    assert row.status == "paid" and row.provider_ref == "po_1"
    assert db.get(EscrowMilestone, mid).state == "released"


def test_sending_row_in_its_lease_is_left_alone_and_unverifiable_is_never_reposted(db, make_user):
    fake = NoIdemFake()
    providers.set_providers(card=fake)
    _did, mid = _card_releasing(db, make_user)
    row = db.scalars(select(EscrowPayout).where(EscrowPayout.milestone_id == mid)).one()
    row.status, row.sent_at = "sending", utcnow()
    db.flush()
    with pytest.raises(payoutsend.PayoutInFlight):
        payout.run_payout(db, {"milestone_id": mid})
    row.sent_at = utcnow() - timedelta(hours=1)
    db.flush()
    fake.find_by_key = None  # a partner that cannot be asked
    with pytest.raises(payoutsend.PayoutUnverifiable):
        payout.run_payout(db, {"milestone_id": mid})
    assert fake.posts == []


def test_money_handlers_are_isolated():
    assert {payout.KIND, "escrow.funding_refund"} <= sideeffects._isolated


def test_stripe_find_by_key_lists_and_filters_by_metadata():
    from agora.modules.escrow.stripe_connect import StripeConnectEscrow

    calls = []
    pages = [{"data": [{"id": "po_a", "status": "paid", "metadata": {"agora_key": "other"}}], "has_more": True},
             {"data": [{"id": "po_b", "status": "in_transit", "metadata": {"agora_key": "release:m1"}}],
              "has_more": False}]

    def transport(method, url, form, headers):
        calls.append((method, url, dict(form), dict(headers)))
        return pages[len(calls) - 1] if method == "GET" else {"id": "po_new", "status": "pending"}

    s = StripeConnectEscrow(transport, "whsec")
    found = s.find_by_key("release", "release:m1", hold_ref="pi_1", seller_account="acct_1", since=utcnow())
    assert found == {"ref": "po_b", "status": "pending", "payout_status": "in_transit"}
    assert calls[0][0] == "GET" and calls[0][3]["Stripe-Account"] == "acct_1" and "created[gte]" in calls[0][2]
    assert calls[1][2]["starting_after"] == "po_a"
    s.release("pi_1", "acct_1", 100, 0, "release:m2")
    assert calls[-1][2]["metadata[agora_key]"] == "release:m2"  # every payout carries its key for the lookup


# --- #5: a rejected held funding is refunded where the money landed ----------------------------------------------
def test_rejected_held_funding_refunds_on_the_account_it_landed_on(client, db, make_user, monkeypatch):
    buyer, seller, mod = make_user(), make_user(), make_user()
    did = _accepted(db, buyer, seller)
    service.onboard_seller(db, did, seller.id, "CA", "https://a.example/r", "https://a.example/f")
    service.fund(db, did, buyer.id)
    db.commit()
    fake, seen = providers.get_card_provider(), []
    real = fake.refund
    monkeypatch.setattr(fake, "refund", lambda *a, **kw: seen.append(kw.get("seller_account")) or real(*a, **kw))
    raw = json.dumps({"type": "funded", "hold_ref": service.get_deal(db, did).hold_ref, "account": "acct_other"}).encode()
    assert client.post("/v1/escrow/webhooks/card", content=raw, headers={"X-Signature": fake.sign(raw)}).json()["held"]
    r = client.post(f"/v1/escrow/deals/{did}/funding-review", json={"accept": False}, headers=auth(mod, "moderator"))
    assert r.status_code == 200, r.text
    assert seen == ["acct_other"]
    db.expire_all()
    assert service.get_deal(db, did).seller_account != "acct_other"
    # the refund side effect again (a retry): found at the partner by key, not refunded twice
    from agora.modules.escrow import webhooks

    hold = db.scalars(select(EscrowEvent).where(EscrowEvent.deal_id == did,
                                                EscrowEvent.action == "funding_reviewed")).one().data["hold_ref"]
    webhooks.refund_rejected_funding(db, {"deal_id": did, "hold_ref": hold, "amount_minor": 1000,
                                          "account": "acct_other"})
    assert seen == ["acct_other"]
