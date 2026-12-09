"""Release rules: passed automatic checks, review-window and deadline time-outs (idempotent tick), stablecoin fake."""
import hashlib
from datetime import timedelta

import pytest

from agora.core import sideeffects
from agora.core.errors import Conflict
from agora.core.ids import utcnow
from agora.modules.escrow import api, providers, service
from agora.modules.escrow.stablecoin import FakeStablecoinEscrow

H = hashlib.sha256(b"x").hexdigest()


def _funded(db, buyer, seller, milestones, card=None):
    did = api.create_deal(db, buyer.id, seller.id, "d", milestones, card=card or {"review_window_hours": 24,
                                                                                 "grace_hours": 12})["id"]
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, seller.id)
    api.fund(db, did, buyer.id)
    api.mark_funded(db, did)
    return did


def test_hash_check_releases_without_buyer(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _funded(db, buyer, seller, [{"amount_minor": 1000, "condition": "hash_match", "params": {"sha256": H}}])
    mid = service.milestones(db, did)[0].id
    api.deliver(db, did, mid, seller.id, [hashlib.sha256(b"other").hexdigest()])
    with pytest.raises(Conflict):
        api.release_on_check(db, did, mid)
    did2 = _funded(db, buyer, seller, [{"amount_minor": 1000, "condition": "hash_match", "params": {"sha256": H}}])
    mid2 = service.milestones(db, did2)[0].id
    api.deliver(db, did2, mid2, seller.id, [H])
    api.release_on_check(db, did2, mid2)
    sideeffects.drain(db)  # card payouts run after commit (outbox)
    out = api.deal_status(db, did2)
    assert out["state"] == "closed" and out["milestones"][0]["payout"]["outcome"] == "check_release"


def test_score_threshold_and_referee(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _funded(db, buyer, seller, [{"amount_minor": 500, "condition": "score_threshold",
                                       "params": {"threshold": 0.8}},
                                      {"amount_minor": 500, "condition": "referee_check",
                                       "params": {"check": {"rows": 100}}}])
    m1, m2 = [m.id for m in service.milestones(db, did)]
    api.deliver(db, did, m1, seller.id)
    with pytest.raises(Conflict):
        api.release_on_check(db, did, m1)  # no score yet
    api.record_score(db, did, m1, 0.7, "houseexam")
    with pytest.raises(Conflict):
        api.release_on_check(db, did, m1)
    api.record_score(db, did, m1, 0.85, "houseexam")
    api.release_on_check(db, did, m1)
    api.deliver(db, did, m2, seller.id)
    api.record_referee_result(db, did, m2, {"answers": {"q1": "yes", "q2": "cannot_say"}, "output_valid": True})
    with pytest.raises(Conflict):
        api.release_on_check(db, did, m2)
    api.record_referee_result(db, did, m2, {"answers": {"q1": "yes", "q2": "yes"}, "output_valid": True})
    api.release_on_check(db, did, m2)
    sideeffects.drain(db)  # card payouts run after commit (outbox)
    assert api.deal_status(db, did)["state"] == "closed"


def test_silent_buyer_auto_release_is_idempotent(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _funded(db, buyer, seller, [{"amount_minor": 1000}])
    mid = service.milestones(db, did)[0].id
    api.deliver(db, did, mid, seller.id)
    assert api.tick(db, utcnow() + timedelta(hours=23)) == []
    acts = api.tick(db, utcnow() + timedelta(hours=25))
    assert acts == [{"deal_id": did, "milestone_id": mid, "action": "timeout_release"}]
    sideeffects.drain(db)  # card payouts run after commit (outbox)
    assert api.tick(db, utcnow() + timedelta(hours=50)) == []
    assert api.deal_status(db, did)["state"] == "closed"
    releases = [c for c in providers.get_card_provider().calls if c[0] == "release"]
    assert len(releases) == 1


def test_failed_automatic_check_never_releases_by_silence(db, make_user):
    buyer, seller = make_user(), make_user()
    did = _funded(db, buyer, seller, [{"amount_minor": 1000, "condition": "hash_match", "params": {"sha256": H}}])
    mid = service.milestones(db, did)[0].id
    api.deliver(db, did, mid, seller.id, [hashlib.sha256(b"wrong").hexdigest()])
    assert api.tick(db, utcnow() + timedelta(days=30)) == []


def test_seller_misses_deadline_refund(db, make_user):
    buyer, seller = make_user(), make_user()
    dl = (utcnow() + timedelta(hours=10)).isoformat()
    did = _funded(db, buyer, seller, [{"amount_minor": 600}, {"amount_minor": 400}],
                  card={"delivery_deadline": dl, "grace_hours": 12})
    m1, _m2 = [m.id for m in service.milestones(db, did)]
    api.deliver(db, did, m1, seller.id)
    api.approve_release(db, did, m1, buyer.id)
    sideeffects.drain(db)  # card payouts run after commit (outbox)
    assert api.tick(db, utcnow() + timedelta(hours=21)) == []  # within grace
    acts = api.tick(db, utcnow() + timedelta(hours=23))
    assert [a["action"] for a in acts] == ["timeout_refund"]
    sideeffects.drain(db)  # card payouts run after commit (outbox)
    st = api.deal_status(db, did)
    assert st["state"] == "closed" and st["outcome"] == "mixed"
    assert api.tick(db, utcnow() + timedelta(days=9)) == []


def test_disputed_deals_are_frozen(db, make_user, monkeypatch):
    from agora.modules.escrow import settlement

    buyer, seller = make_user(), make_user()
    did = _funded(db, buyer, seller, [{"amount_minor": 1000, "deadline": (utcnow() + timedelta(hours=1)).isoformat()}])

    def _none():
        raise ImportError

    monkeypatch.setattr(settlement, "_governance", _none)
    settlement.open_dispute(db, did, buyer.id, "x")
    assert api.tick(db, utcnow() + timedelta(days=10)) == []


def test_stablecoin_fake_allows_only_three_outcomes():
    sc = FakeStablecoinEscrow()
    ref = sc.open_escrow("deal1", "0xbuyer", "0xseller", "0xarb", 1000)
    sc.deposit(ref, 1000)
    with pytest.raises(PermissionError):
        sc.arbiter_rule(ref, "0xagora", "pay_seller")
    with pytest.raises(ValueError):
        sc.arbiter_rule(ref, "0xarb", "send_elsewhere")
    with pytest.raises(PermissionError):
        sc.release(ref, "0xseller")
    paid = sc.arbiter_rule(ref, "0xarb", "split", 3000)
    assert paid == {"0xbuyer": 300, "0xseller": 700} and set(paid) == {"0xbuyer", "0xseller"}
    with pytest.raises(ValueError):
        sc.open_escrow("d", "0xa", "0xa", "0xb", 1)
