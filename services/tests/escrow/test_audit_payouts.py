"""Audit C2/M11/M4/M13: card payouts claimed once and paid after commit with server-only keys; local disputes
resolve once; indexed arbiter lookup; the block check fails closed."""
import sys
import types
from datetime import timedelta

import pytest
from fastapi import HTTPException

from agora.core import sideeffects
from agora.core.errors import Conflict
from agora.core.ids import utcnow
from agora.modules.escrow import api, payout, providers, service, settlement
from agora.modules.escrow.models import EscrowDeal, EscrowDispute, EscrowEvent, EscrowMilestone
from tests.conftest import auth


def _delivered(db, buyer, seller, amounts=(1000,)):
    did = api.create_deal(db, buyer.id, seller.id, "deal", [{"amount_minor": a} for a in amounts])["id"]
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, seller.id)
    api.fund(db, did, buyer.id)
    api.mark_funded(db, did)
    for m in service.milestones(db, did):
        service.deliver(db, did, m.id, seller.id)
    return did


def _releases():
    return [c for c in providers.get_card_provider().calls if c[0] == "release"]


def test_approval_pays_after_commit_with_server_key_only(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller)
    mid = service.milestones(db, did)[0].id
    ms = settlement.approve_release(db, did, mid, buyer.id, idem_key="client-key-1")
    assert ms.state == "releasing" and _releases() == []  # nothing paid inside the transaction
    # a retry with a different client key does not claim again
    settlement.approve_release(db, did, mid, buyer.id, idem_key="client-key-2")
    sideeffects.drain(db)
    fake = providers.get_card_provider()
    assert len(_releases()) == 1 and [k for k in fake._done if not k.startswith("fund:")] == [f"release:{mid}"]
    assert service.milestones(db, did)[0].state == "released"
    assert service.get_deal(db, did).state == "closed"


def test_failure_after_provider_call_retries_with_same_key(db, make_user, monkeypatch):
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller)
    mid = service.milestones(db, did)[0].id
    settlement.approve_release(db, did, mid, buyer.id)
    from agora.modules.escrow import service as svc

    real_record, boom = svc.record, {"on": True}

    def flaky_record(db_, deal, actor, action, *a, **kw):
        if boom["on"] and action == "milestone_released":
            raise RuntimeError("db hiccup after the provider call")
        return real_record(db_, deal, actor, action, *a, **kw)

    monkeypatch.setattr(svc, "record", flaky_record)
    assert sideeffects.drain(db)["retry"] == 1
    assert service.milestones(db, did)[0].state == "releasing"
    boom["on"] = False
    assert sideeffects.drain(db)["done"] == 1
    assert service.milestones(db, did)[0].state == "released"
    assert len(_releases()) == 1  # the provider saw the same key twice and paid once


def test_reconcile_redrives_stuck_payout(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller)
    mid = service.milestones(db, did)[0].id
    settlement.approve_release(db, did, mid, buyer.id)
    db.flush()
    for row in db.query(sideeffects.SideEffect).all():  # the outbox row was lost / went dead
        row.status = "dead"
    assert api.tick(db, utcnow() + timedelta(minutes=1)) == []  # not stuck yet
    acts = api.tick(db, utcnow() + timedelta(minutes=30))
    assert acts == [{"deal_id": did, "milestone_id": mid, "action": "payout_retry"}]
    sideeffects.drain(db)
    assert service.milestones(db, did)[0].state == "released" and len(_releases()) == 1


def test_kill_switch_holds_a_claimed_payout(db, make_user, monkeypatch):
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller)
    mid = service.milestones(db, did)[0].id
    settlement.approve_release(db, did, mid, buyer.id)
    from agora.modules.escrow import killswitch

    monkeypatch.setattr(killswitch, "payments_paused", lambda db: True)
    assert sideeffects.drain(db)["retry"] == 1 and _releases() == []
    monkeypatch.setattr(killswitch, "payments_paused", lambda db: False)
    sideeffects.drain(db)
    assert len(_releases()) == 1


def test_resolution_applies_once_and_skips_inflight_release(db, make_user, monkeypatch):
    monkeypatch.setattr(settlement, "_governance", lambda: (_ for _ in ()).throw(ImportError()))
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller, amounts=(600, 400))
    m1, _m2 = [m.id for m in service.milestones(db, did)]
    settlement.approve_release(db, did, m1, buyer.id)  # payout in flight
    dispute_id = settlement.open_dispute(db, did, buyer.id, "late")["dispute_id"]
    split = {"buyer_bps": 10_000, "seller_bps": 0}
    settlement.apply_resolution(db, dispute_id, split)
    settlement.apply_resolution(db, dispute_id, {"buyer_bps": 0, "seller_bps": 10_000})  # ignored: already applied
    sideeffects.drain(db)
    a, b = service.milestones(db, did)
    assert a.state == "released" and b.state == "refunded"
    refunds = [c for c in providers.get_card_provider().calls if c[0] == "refund"]
    assert len(refunds) == 1 and len(_releases()) == 1
    assert db.query(EscrowEvent).filter_by(deal_id=did, action="resolution_applied").count() == 1
    assert service.get_deal(db, did).state == "closed"


def test_resolve_local_only_once_and_only_open(client, db, make_user, monkeypatch):
    monkeypatch.setattr(settlement, "_governance", lambda: (_ for _ in ()).throw(ImportError()))
    buyer, seller, mod = make_user(), make_user(), make_user()
    did = _delivered(db, buyer, seller)
    dispute_id = settlement.open_dispute(db, did, buyer.id, "x")["dispute_id"]
    db.commit()
    url = f"/v1/escrow/disputes/{dispute_id}/resolve"
    r = client.post(url, json={"buyer_bps": 5000, "seller_bps": 5000}, headers=auth(mod, "moderator"))
    assert r.status_code == 200 and r.json()["state"] == "closed", r.text
    r = client.post(url, json={"buyer_bps": 0, "seller_bps": 10000}, headers=auth(mod, "moderator"))
    assert r.status_code == 409
    db.expire_all()
    assert db.get(EscrowDispute, dispute_id).resolution == {"buyer_bps": 5000, "seller_bps": 5000}
    assert len(_releases()) == 1


def test_resolve_local_refuses_when_deal_not_disputed(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller)
    d = EscrowDispute(deal_id=did, opened_by=buyer.id, statement="stale")
    db.add(d)
    db.flush()
    with pytest.raises(Conflict):
        settlement.resolve_local(db, d.id, buyer.id, True, 10_000, 0)
    assert db.get(EscrowDispute, d.id).status == "open"


def test_arbiter_lookup_uses_indexed_column(db, make_user):
    buyer, seller, arb, other = make_user(), make_user(), make_user(), make_user()
    d1 = api.create_deal(db, buyer.id, seller.id, "a", [{"amount_minor": 10}], arbiter_id=arb.id)["id"]
    d2 = api.create_deal(db, buyer.id, seller.id, "b", [{"amount_minor": 10}], arbiter_id=other.id)["id"]
    assert db.get(EscrowDeal, d1).arbiter_id == arb.id and db.get(EscrowDeal, d2).arbiter_id == other.id
    assert service.arbiter_deal_ids(db, arb.id) == [d1]
    assert service.arbiter_deal_ids(db, make_user().id) == []


def test_block_check_fails_closed_without_moderation(db, make_user, monkeypatch):
    buyer, seller = make_user(), make_user()
    monkeypatch.setitem(sys.modules, "agora.modules.moderation", types.ModuleType("agora.modules.moderation"))
    monkeypatch.delitem(sys.modules, "agora.modules.moderation.api", raising=False)
    with pytest.raises(HTTPException) as exc:
        api.create_deal(db, buyer.id, seller.id, "d", [{"amount_minor": 10}])
    assert exc.value.status_code == 503


def test_payout_helpers_ignore_non_pending(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller)
    mid = service.milestones(db, did)[0].id
    payout.run_payout(db, {"milestone_id": mid})  # delivered, not claimed: nothing happens
    payout.run_payout(db, {"milestone_id": "missing"})
    assert db.get(EscrowMilestone, mid).state == "delivered" and _releases() == []
