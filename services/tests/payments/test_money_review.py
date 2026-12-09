"""Independent review (money lane): cumulative partial refunds (#2) and card top-ups only into the pay-it-forward
pool (#4). The reviewer's probe asserted the bug (second partial refund dropped); this asserts the fix."""
import hashlib
import hmac
import json

from sqlalchemy import select

from agora.modules.payments import checkout as co
from agora.modules.payments import ledger
from agora.modules.payments.models import Checkout, LedgerTransaction, WebhookInbox
from agora.modules.payments.providers import get_provider
from tests.conftest import auth


def _sig(body):
    fake = get_provider("fake")
    return {"x-fake-signature": hmac.new(fake.webhook_secret.encode(), body, hashlib.sha256).hexdigest()}


def _paid_checkout(client, db, make_user, amount=1000):
    u = make_user("P")
    w = ledger.get_or_create(db, "user", u.id)
    db.commit()
    c = co.create_checkout(db, w.id, u.id, amount, "card")
    db.commit()
    base = {"ref": c["url"].rsplit("/", 1)[-1], "checkout_id": c["checkout_id"], "currency": "USD"}

    def post(eid, kind, amount_minor):
        b = json.dumps({**base, "id": eid, "kind": kind, "amount_minor": amount_minor}).encode()
        return client.post("/v1/payments/webhooks/fake", content=b, headers=_sig(b))

    assert post("e_paid", "paid", amount).status_code == 200
    return w.id, c["checkout_id"], post


def _state(db, wid, cid):
    db.expire_all()
    c = db.get(Checkout, cid)
    return ledger.balance(db, wid), c.status, c.refunded_minor


def test_partial_refunds_are_cumulative(client, db, make_user):
    wid, cid, post = _paid_checkout(client, db, make_user)
    assert post("e1", "refunded", 300).json()["status"] == "paid"
    assert _state(db, wid, cid) == (700, "paid", 300)
    assert post("e2", "refunded", 600).json()["status"] == "paid"  # Stripe amount_refunded: cumulative
    assert _state(db, wid, cid) == (400, "paid", 600)
    assert post("e2b", "refunded", 600).status_code == 200  # same total, new event id: nothing more
    assert post("e0", "refunded", 300).status_code == 200  # an older, smaller total arriving late: nothing
    assert _state(db, wid, cid) == (400, "paid", 600)
    assert post("e3", "refunded", 1000).json()["status"] == "refunded"
    assert _state(db, wid, cid) == (0, "refunded", 1000)
    keys = sorted(t.idempotency_key for t in db.scalars(select(LedgerTransaction).where(LedgerTransaction.kind == "refund")))
    assert keys == [f"refund:{cid}:1000", f"refund:{cid}:300", f"refund:{cid}:600"]
    assert post("e_paid_again", "paid", 1000).json()["status"] == "refunded"  # a late "paid" credits nothing
    assert _state(db, wid, cid)[0] == 0


def test_full_refund_without_amount_and_over_refund_held(client, db, make_user):
    wid, cid, post = _paid_checkout(client, db, make_user)
    assert post("e1", "refunded", 1001).json()["status"] == "held_for_review"
    assert _state(db, wid, cid) == (1000, "paid", 0)
    assert db.scalar(select(WebhookInbox.status).where(WebhookInbox.event_id == "e1")) == "held"
    assert post("e2", "refunded", None).json()["status"] == "refunded"  # no amount: the whole top-up
    assert _state(db, wid, cid) == (0, "refunded", 1000)


def test_card_topups_only_into_the_pay_it_forward_pool(client, db, make_user):
    u = make_user()
    escrow_wallet = ledger.get_or_create(db, "pool", "escrow_deal:d1")
    fees = ledger.get_or_create(db, "pool", "escrow_fees")
    pif = ledger.get_or_create(db, "pool", ledger.POOL_OWNER_ID)
    db.commit()
    for w in (escrow_wallet, fees):
        r = client.post(f"/v1/payments/wallets/{w.id}/checkout", json={"amount_minor": 500}, headers=auth(u))
        assert r.status_code == 403, r.text
    r = client.post(f"/v1/payments/wallets/{pif.id}/checkout", json={"amount_minor": 500}, headers=auth(u))
    assert r.status_code == 200, r.text
