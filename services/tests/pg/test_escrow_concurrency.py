"""Audit C2/M11 on real Postgres: concurrent approvals, resolutions and payout retries pay exactly once."""
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import timedelta

import pytest

from agora.core import sideeffects
from agora.core.db import session_factory
from agora.core.errors import Conflict
from agora.core.ids import utcnow
from agora.modules.escrow import api, compliance, providers, rules, service, settlement
from agora.modules.escrow.models import EscrowDispute, EscrowEvent, EscrowMilestone

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")


@dataclass
class CountingCard(providers.FakeCardEscrow):
    """Counts every provider invocation (before key dedupe) and is slow, to widen any race window."""

    raw: list = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def release(self, hold_ref, seller_account, amount_minor, fee_minor, idempotency_key, currency="usd"):
        with self.lock:
            self.raw.append(("release", idempotency_key))
        time.sleep(0.05)
        with self.lock:
            return super().release(hold_ref, seller_account, amount_minor, fee_minor, idempotency_key, currency)

    def refund(self, hold_ref, amount_minor, idempotency_key, seller_account=None):
        with self.lock:
            self.raw.append(("refund", idempotency_key))
        time.sleep(0.05)
        with self.lock:
            return super().refund(hold_ref, amount_minor, idempotency_key, seller_account)


@pytest.fixture(autouse=True)
def _card():
    card = CountingCard()
    providers.set_providers(card=card)
    compliance.set_config()
    yield card
    providers.set_providers()
    compliance.set_config()


def _race(n, fn):
    barrier, out = threading.Barrier(n), [None] * n

    def run(i):
        s = session_factory()()
        try:
            barrier.wait()
            out[i] = fn(s, i)
            s.commit()  # after_commit runs the outbox payout in a fresh session
        except Exception as exc:  # noqa: BLE001 - collected and asserted
            s.rollback()
            out[i] = exc
        finally:
            s.close()

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return out


def _delivered(db, buyer, seller, amounts=(1000,)):
    did = api.create_deal(db, buyer.id, seller.id, "deal", [{"amount_minor": a} for a in amounts])["id"]
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, seller.id)
    api.fund(db, did, buyer.id)
    api.mark_funded(db, did)
    for m in service.milestones(db, did):
        service.deliver(db, did, m.id, seller.id)
    db.commit()
    return did


def _count(action, did):
    with session_factory()() as s:
        return s.query(EscrowEvent).filter_by(deal_id=did, action=action).count()


def test_concurrent_approvals_release_once(db, make_user, _card):
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller)
    mid = service.milestones(db, did)[0].id
    out = _race(4, lambda s, i: settlement.approve_release(s, did, mid, buyer.id, idem_key=f"client-{i}").state)
    assert not [o for o in out if isinstance(o, Exception)], out
    assert _card.raw == [("release", f"release:{mid}")]
    assert _count("release_approved", did) == 1 and _count("milestone_released", did) == 1
    with session_factory()() as s:
        assert s.get(EscrowMilestone, mid).state == "released"
        assert service.get_deal(s, did).state == "closed"


def test_approval_racing_timeout_tick_pays_once(db, make_user, _card):
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller)
    mid = service.milestones(db, did)[0].id
    later = utcnow() + timedelta(days=30)
    calls = [lambda s: settlement.approve_release(s, did, mid, buyer.id), lambda s: rules.tick(s, later)]
    out = _race(2, lambda s, i: calls[i](s))
    assert not [o for o in out if isinstance(o, Exception)], out
    assert len([c for c in _card.raw if c[0] == "release"]) == 1


def test_concurrent_resolutions_refund_and_transfer_once(db, make_user, _card, monkeypatch):
    monkeypatch.setattr(settlement, "_governance", lambda: (_ for _ in ()).throw(ImportError()))
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller, amounts=(600, 400))
    dispute_id = settlement.open_dispute(db, did, buyer.id, "late")["dispute_id"]
    db.commit()
    splits = [{"buyer_bps": 5000, "seller_bps": 5000}, {"buyer_bps": 2500, "seller_bps": 7500}] * 2
    out = _race(4, lambda s, i: settlement.apply_resolution(s, dispute_id, splits[i]))
    assert not [o for o in out if isinstance(o, Exception)], out
    assert len([c for c in _card.raw if c[0] == "refund"]) == 2  # one per milestone
    assert len([c for c in _card.raw if c[0] == "release"]) == 2
    assert len(set(_card.raw)) == 4 and _count("resolution_applied", did) == 1
    with session_factory()() as s:
        assert service.get_deal(s, did).state == "closed"


def test_concurrent_local_resolve_only_one_wins(db, make_user, _card, monkeypatch):
    monkeypatch.setattr(settlement, "_governance", lambda: (_ for _ in ()).throw(ImportError()))
    buyer, seller, mod = make_user(), make_user(), make_user()
    did = _delivered(db, buyer, seller)
    dispute_id = settlement.open_dispute(db, did, buyer.id, "x")["dispute_id"]
    db.commit()
    out = _race(3, lambda s, i: settlement.resolve_local(s, dispute_id, mod.id, True, 10_000 - i * 1000, i * 1000))
    wins = [o for o in out if isinstance(o, dict)]
    assert len(wins) == 1 and all(isinstance(o, Conflict) for o in out if not isinstance(o, dict)), out
    with session_factory()() as s:
        assert s.get(EscrowDispute, dispute_id).status == "resolved"
    assert len(_card.raw) <= 2 and len(set(_card.raw)) == len(_card.raw)


def test_failure_after_provider_call_then_concurrent_retries_pay_once(db, make_user, _card, monkeypatch):
    buyer, seller = make_user(), make_user()
    did = _delivered(db, buyer, seller)
    mid = service.milestones(db, did)[0].id
    real_record, boom = service.record, {"on": True}

    def flaky(db_, deal, actor, action, *a, **kw):
        if boom["on"] and action == "milestone_released":
            raise RuntimeError("crash after the provider call")
        return real_record(db_, deal, actor, action, *a, **kw)

    monkeypatch.setattr(service, "record", flaky)
    settlement.approve_release(db, did, mid, buyer.id)
    db.commit()  # after_commit: provider pays, recording fails -> the row stays pending
    assert _card.raw == [("release", f"release:{mid}")]
    assert service.milestones(db, did)[0].state == "releasing"
    boom["on"] = False
    far = utcnow() + timedelta(days=1)
    out = _race(3, lambda s, i: sideeffects.run_pending(s, now=far) if i < 2 else rules.tick(s, far))
    assert not [o for o in out if isinstance(o, Exception)], out
    with session_factory()() as s:
        assert s.get(EscrowMilestone, mid).state == "released"
    assert set(_card.raw) == {("release", f"release:{mid}")}  # every retry reused the server key
    assert len(_card._done) == 2  # fund + one release: the provider paid once
    assert _count("milestone_released", did) == 1
