"""Kimi C2/C3/C4/H11 on real Postgres: votes fund once, ledger settles once, webhooks transition once."""
import json
import os
import threading

import pytest

from agora.core import sideeffects
from agora.core.db import session_factory
from agora.core.groups import create_group
from agora.modules.escrow import api, compliance, fundingvote, providers, service, settlement, walletrail
from agora.modules.escrow.models import EscrowDeal, EscrowEvent, EscrowMilestone, EscrowPayout

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")


@pytest.fixture(autouse=True)
def _fresh():
    providers.set_providers()
    compliance.set_config()
    yield
    providers.set_providers()
    compliance.set_config()


def _race(n, fn):
    barrier, out = threading.Barrier(n), [None] * n

    def run(i):
        s = session_factory()()
        try:
            barrier.wait()
            out[i] = fn(s, i)
            s.commit()
        except Exception as exc:  # noqa: BLE001 - collected and asserted
            s.rollback()
            out[i] = exc
        finally:
            s.close()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return out


def _count(action, did):
    with session_factory()() as s:
        return s.query(EscrowEvent).filter_by(deal_id=did, action=action).count()


def _accepted(db, buyer, seller, amounts=(1000,), **kw):
    did = api.create_deal(db, buyer.id, seller.id, "deal", [{"amount_minor": a} for a in amounts], **kw)["id"]
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, seller.id)
    return did


def _group_deal(db, make_user, topup=10_000):
    from agora.modules.governance import service as gov
    from agora.modules.payments import api as payments

    admin, seller = make_user(), make_user()
    group = create_group(db, "Lab", admin.id)
    did = _accepted(db, admin, seller, buyer_group_id=group.id)
    gw = payments.get_or_create_wallet(db, "group", group.id, "USD")["wallet_id"]
    payments.credit_wallet(db, gw, topup, "top up", f"topup-{did}")
    vote = fundingvote.propose_vote(db, did, admin.id)["id"]
    gov.cast_vote(db, vote, admin.id, "yes")
    db.commit()
    return admin, seller, group, did, gw, vote


def _balance(wallet_id):
    from agora.modules.payments import api as payments

    with session_factory()() as s:
        return payments.wallet_balance(s, wallet_id)


def test_one_vote_funds_one_deal_once_under_race(db, make_user):
    admin, seller, group, did, gw, vote = _group_deal(db, make_user)
    other = _accepted(db, admin, seller, buyer_group_id=group.id)
    db.commit()
    targets = [did, did, other, other]
    out = _race(4, lambda s, i: service.fund(s, targets[i], admin.id, vote_id=vote)["state"])
    assert out[0] == "funded" and out[1] == "funded", out  # same deal: idempotent
    assert all(isinstance(o, Exception) for o in out[2:]), out  # the vote is bound to `did`
    assert _count("funded", did) == 1 and _count("funded", other) == 0
    assert _balance(gw) == 9_000
    with session_factory()() as s:
        assert s.query(EscrowDeal).filter_by(group_vote_id=vote).count() == 1
        assert walletrail.balance(s, service.get_deal(s, did)) == 1_000


def test_group_wallet_concurrent_approvals_post_once(db, make_user):
    admin, seller, _group, did, _gw, vote = _group_deal(db, make_user)
    service.fund(db, did, admin.id, vote_id=vote)
    mid = service.milestones(db, did)[0].id
    service.deliver(db, did, mid, seller.id)
    db.commit()
    out = _race(4, lambda s, i: settlement.approve_release(s, did, mid, admin.id, idem_key=f"c-{i}").state)
    assert not [o for o in out if isinstance(o, Exception)], out
    with session_factory()() as s:
        sideeffects.drain(s)
        s.commit()
    with session_factory()() as s:
        ms = s.get(EscrowMilestone, mid)
        assert ms.state == "released" and service.get_deal(s, did).state == "closed"
        from agora.modules.payments import api as payments

        seller_w = payments.get_or_create_wallet(s, "user", seller.id, "USD")["wallet_id"]
        fee_w = payments.get_or_create_wallet(s, "pool", walletrail.FEE_POOL, "USD")["wallet_id"]
        assert payments.wallet_balance(s, seller_w) == ms.payout["seller_net"]
        assert payments.wallet_balance(s, fee_w) == ms.payout["fee"]
        assert walletrail.balance(s, service.get_deal(s, did)) == 0
    assert _count("milestone_released", did) == 1
    assert not [c for c in providers.get_card_provider().calls if c[0] in ("release", "refund")]


def test_duplicate_concurrent_payout_webhooks_settle_once(db, make_user):
    providers.get_card_provider().release_status = "pending"
    buyer, seller = make_user(), make_user()
    did = _accepted(db, buyer, seller)
    service.fund(db, did, buyer.id)
    api.mark_funded(db, did)
    mid = service.milestones(db, did)[0].id
    service.deliver(db, did, mid, seller.id)
    settlement.approve_release(db, did, mid, buyer.id)
    db.commit()  # outbox: the partner accepts the payout (pending)
    with session_factory()() as s:
        row = s.query(EscrowPayout).filter_by(milestone_id=mid).one()
        assert row.status == "pending"
        ref = row.provider_ref
    fake = providers.get_card_provider()
    bodies = [json.dumps({"type": "released", "object_id": ref, "event_id": f"evt_{i % 2}"}).encode()
              for i in range(4)]
    out = _race(4, lambda s, i: service.card_webhook(s, bodies[i], fake.sign(bodies[i])))
    assert not [o for o in out if isinstance(o, Exception)], out
    assert _count("milestone_released", did) == 1 and _count("closed", did) == 1


def test_duplicate_concurrent_funding_webhooks_fund_once(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _accepted(db, buyer, seller)
    service.fund(db, did, buyer.id)
    db.commit()
    with session_factory()() as s:
        hold = service.get_deal(s, did).hold_ref
    fake = providers.get_card_provider()
    body = json.dumps({"type": "funded", "hold_ref": hold}).encode()
    out = _race(4, lambda s, i: service.card_webhook(s, body, fake.sign(body)))
    assert not [o for o in out if isinstance(o, Exception)], out
    assert _count("funded", did) == 1
