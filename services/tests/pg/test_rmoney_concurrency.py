"""Review money #3 on real Postgres: a payout interrupted after the partner answered, then retried by concurrent
workers, is paid exactly once (the partner here has NO idempotency: every POST would create a new payout)."""
import os
import threading
import time
from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core import sideeffects
from agora.core.db import session_factory
from agora.core.ids import utcnow
from agora.modules.escrow import compliance, payout, providers, service, settlement
from agora.modules.escrow.models import EscrowMilestone, EscrowPayout

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")


class SlowNoIdemFake(providers.FakeCardEscrow):
    def __init__(self) -> None:
        super().__init__()
        self.posts: list[dict] = []
        self.lookups = 0

    def release(self, hold_ref, seller_account, amount_minor, fee_minor, idempotency_key, currency="usd"):
        time.sleep(0.2)
        res = {"ref": f"po_{len(self.posts) + 1}", "status": "paid", "amount_minor": amount_minor, "key": idempotency_key}
        self.posts.append(res)
        return res

    def find_by_key(self, op, idempotency_key, *, hold_ref="", seller_account=None, since=None):
        self.lookups += 1
        time.sleep(0.1)
        return next((dict(p) for p in self.posts if p["key"] == idempotency_key), None)


@pytest.fixture(autouse=True)
def _fresh():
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


def _releasing(db, make_user):
    from agora.modules.escrow import api

    buyer, seller = make_user(), make_user()
    did = api.create_deal(db, buyer.id, seller.id, "deal", [{"amount_minor": 1000}])["id"]
    service.propose(db, did, buyer.id)
    service.sign(db, did, buyer.id)
    service.sign(db, did, seller.id)
    api.fund(db, did, buyer.id)
    api.mark_funded(db, did)
    mid = service.milestones(db, did)[0].id
    service.deliver(db, did, mid, seller.id)
    settlement.approve_release(db, did, mid, buyer.id)
    db.info.pop("agora_sideeffects_pending", None)  # the workers below run it, not the after-commit hook
    db.commit()
    return did, mid


def _isolated_handler(mid):
    def fn(s, _i):
        s.info[sideeffects.ISOLATED_SESSION] = True
        payout.run_payout(s, {"milestone_id": mid})
        return "ok"
    return fn


def test_crash_after_partner_answered_then_concurrent_retries_pay_once(db, make_user):
    fake = SlowNoIdemFake()
    providers.set_providers(card=fake)
    _did, mid = _releasing(db, make_user)
    row = db.scalars(select(EscrowPayout).where(EscrowPayout.milestone_id == mid)).one()
    # the state a hard crash leaves: `sending` committed, the partner created the payout, no answer recorded
    fake.posts.append({"ref": "po_1", "status": "paid", "amount_minor": row.amount_minor, "key": row.key})
    row.status, row.sent_at = "sending", utcnow() - timedelta(minutes=30)
    db.commit()
    later = utcnow() + timedelta(hours=1)
    out = _race(6, lambda s, i: sideeffects.run_pending(s, now=later) if i % 2 else _isolated_handler(mid)(s, i))
    assert len(fake.posts) == 1, (fake.posts, out)
    db.expire_all()
    row = db.get(EscrowPayout, row.id)
    assert row.status == "paid" and row.provider_ref == "po_1"
    assert db.get(EscrowMilestone, mid).state == "released"


def test_fresh_payout_raced_by_many_workers_is_posted_once(db, make_user):
    fake = SlowNoIdemFake()
    providers.set_providers(card=fake)
    _did, mid = _releasing(db, make_user)
    out = _race(6, _isolated_handler(mid))
    assert len(fake.posts) == 1, out
    assert sum(1 for o in out if o == "ok") >= 1
    assert all(o == "ok" or type(o).__name__ == "PayoutInFlight" for o in out), out
    db.expire_all()
    assert db.get(EscrowMilestone, mid).state == "released"
