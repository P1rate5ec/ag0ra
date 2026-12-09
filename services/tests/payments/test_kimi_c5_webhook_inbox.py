"""Kimi audit C5: a verified webhook is stored durably before any 2xx, and is applied exactly once even when it
arrives before its checkout commits, twice, out of order, or while processing fails.

Includes Kimi reproduction #5 (unknown checkout acknowledged with 200), converted to assert the fixed invariant.
SQLite cannot show two uncommitted transactions; "checkout not committed yet" is simulated by hiding the checkout
from the webhook lookup. tests/pg/test_kpay_concurrency.py runs the real race on Postgres.
"""
import hashlib
import hmac
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from agora.core.ids import utcnow
from agora.modules.payments import checkout as co
from agora.modules.payments import inbox, ledger
from agora.modules.payments.models import Checkout, LedgerTransaction, WebhookInbox
from agora.modules.payments.providers import get_provider
from tests.conftest import auth

URL = "/v1/payments/webhooks/fake"


def _signed(payload: dict) -> tuple[bytes, dict]:
    fake = get_provider("fake")
    body = json.dumps(payload).encode()
    return body, {"x-fake-signature": hmac.new(fake.webhook_secret.encode(), body, hashlib.sha256).hexdigest()}


def _event(c: dict, kind: str = "paid", eid: str | None = None, **over) -> tuple[bytes, dict]:
    ref = c["url"].rsplit("/", 1)[-1]
    p = {"id": eid or f"evt_{kind}_{ref}", "kind": kind, "ref": ref, "checkout_id": c["checkout_id"],
         "amount_minor": c["amount_minor"], "currency": c["currency"], **over}
    return _signed(p)


@pytest.fixture
def wallet(db, make_user):
    u = make_user("Payer")
    w = ledger.get_or_create(db, "user", u.id)
    db.commit()
    return u, w.id


def _new_checkout(db, wallet, amount=700):
    u, wid = wallet
    c = co.create_checkout(db, wid, u.id, amount, "card")
    db.commit()
    return c


def _rows(db):
    db.expire_all()
    return db.execute(select(WebhookInbox)).scalars().all()


def _credits(db):
    db.expire_all()
    return db.execute(select(LedgerTransaction).where(LedgerTransaction.kind == "credit")).scalars().all()


def test_repro5_unknown_checkout_is_stored_and_not_acknowledged(client, db):
    body, headers = _signed({"id": "evt_test", "kind": "paid", "ref": "fake_cs_nonexistent",
                             "checkout_id": "nonexistent", "amount_minor": 100, "currency": "USD"})
    r = client.post(URL, content=body, headers=headers)
    assert r.status_code == 503 and r.json()["status"] == "pending" and r.json()["reason"] == "unknown_checkout"
    (row,) = _rows(db)
    assert (row.status, row.event_id, row.checkout_id, row.attempts) == ("pending", "evt_test", "nonexistent", 1)


def test_unknown_after_retry_window_goes_to_staff_dead_letter(client, db, make_user):
    body, headers = _signed({"id": "evt_lost", "kind": "paid", "ref": "fake_cs_x", "checkout_id": "x",
                             "amount_minor": 100, "currency": "USD"})
    assert client.post(URL, content=body, headers=headers).status_code == 503
    out = inbox.process_pending(db, utcnow() + inbox.RETRY_WINDOW + timedelta(minutes=1))
    db.commit()  # release the row lock (Postgres) before the provider redelivers
    assert out["dead"] == 1
    assert client.post(URL, content=body, headers=headers).json() == {"status": "dead_letter"}  # stop retrying
    staff, member = make_user("Staff"), make_user("M")
    assert client.get("/v1/payments/admin/webhooks", headers=auth(member)).status_code == 403
    dead = client.get("/v1/payments/admin/webhooks", headers=auth(staff, "admin")).json()
    assert [d["event_id"] for d in dead] == ["evt_lost"] and dead[0]["last_error"] == "unknown_checkout"


def test_webhook_before_checkout_commit_is_applied_when_checkout_commits(client, db, wallet, monkeypatch):
    hidden: set[str] = set()
    real_find = co._find
    monkeypatch.setattr(co, "_find", lambda d, ev: None if ev.checkout_id in hidden else real_find(d, ev))
    u, wid = wallet
    c = co.create_checkout(db, wid, u.id, 900, "card")  # flushed, not committed: the race window
    hidden.add(c["checkout_id"])
    body, headers = _event(c)
    r = client.post(URL, content=body, headers=headers)
    assert r.status_code == 503  # not acknowledged: the provider retries as well
    hidden.clear()
    db.commit()  # the checkout commits -> side effect payments.reconcile_checkout applies the stored event
    (row,) = _rows(db)
    assert row.status == "processed" and row.result == "paid"
    assert ledger.balance(db, wid) == 900 and len(_credits(db)) == 1
    body, headers = _event(c)
    assert client.post(URL, content=body, headers=headers).json() == {"status": "paid"}  # provider retry
    assert ledger.balance(db, wid) == 900 and len(_rows(db)) == 1


def test_duplicate_and_distinct_paid_events_credit_once(client, db, wallet):
    c = _new_checkout(db, wallet)
    for eid in ("evt_1", "evt_1", "evt_2"):
        body, headers = _event(c, eid=eid)
        r = client.post(URL, content=body, headers=headers)
        assert r.status_code == 200 and r.json()["status"] == "paid"
    assert ledger.balance(db, wallet[1]) == 700 and len(_credits(db)) == 1 and len(_rows(db)) == 2


def test_refund_before_payment_waits_then_applies_once(client, db, wallet):
    c = _new_checkout(db, wallet)
    body, headers = _event(c, "refunded")
    assert client.post(URL, content=body, headers=headers).status_code == 503
    assert ledger.balance(db, wallet[1]) == 0
    body, headers = _event(c, "paid")
    assert client.post(URL, content=body, headers=headers).json()["status"] == "paid"
    inbox.process_pending(db)
    db.commit()
    assert ledger.balance(db, wallet[1]) == 0 and db.get(Checkout, c["checkout_id"]).status == "refunded"
    body, headers = _event(c, "paid", eid="evt_late_paid")  # a late paid after the refund
    assert client.post(URL, content=body, headers=headers).json()["status"] == "refunded"
    body, headers = _event(c, "refunded", eid="evt_refund_again")
    assert client.post(URL, content=body, headers=headers).json()["status"] == "refunded"
    db.expire_all()
    assert ledger.balance(db, wallet[1]) == 0 and len(_credits(db)) == 1


def test_paid_after_expired_still_credits(client, db, wallet):
    c = _new_checkout(db, wallet)
    for kind in ("expired", "paid", "expired"):
        body, headers = _event(c, kind, eid=f"evt_{kind}_{utcnow().timestamp()}")
        assert client.post(URL, content=body, headers=headers).status_code == 200
    db.expire_all()
    assert ledger.balance(db, wallet[1]) == 700 and db.get(Checkout, c["checkout_id"]).status == "paid"


def test_processing_failure_is_not_acknowledged_and_worker_retries(client, db, wallet, monkeypatch):
    c = _new_checkout(db, wallet)
    real = co._mark_paid

    def boom(*a, **k):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(co, "_mark_paid", boom)
    body, headers = _event(c)
    r = client.post(URL, content=body, headers=headers)
    assert r.status_code == 503 and r.json()["reason"] == "RuntimeError"
    assert ledger.balance(db, wallet[1]) == 0
    monkeypatch.setattr(co, "_mark_paid", real)
    assert inbox.process_pending(db)["processed"] == 1
    db.commit()
    assert ledger.balance(db, wallet[1]) == 700


@pytest.mark.parametrize("over", [{"amount_minor": 1}, {"amount_minor": 701}, {"currency": "EUR"}],
                         ids=["underpaid", "overpaid", "wrong_currency"])
def test_amount_or_currency_mismatch_is_held_for_review_not_credited(client, db, wallet, make_user, over):
    c = _new_checkout(db, wallet)
    body, headers = _event(c, **over)
    assert client.post(URL, content=body, headers=headers).json() == {"status": "held_for_review"}
    (row,) = _rows(db)
    want = "currency_mismatch" if "currency" in over else "amount_mismatch"
    assert (row.status, row.result) == ("held", want) and ledger.balance(db, wallet[1]) == 0
    assert db.get(Checkout, c["checkout_id"]).status == "pending" and _credits(db) == []
    assert client.post(URL, content=body, headers=headers).json() == {"status": "held_for_review"}  # redelivery
    assert inbox.process_pending(db)["rows"] == 0  # the worker leaves held rows to staff
    staff = make_user("Staff")
    held = client.get("/v1/payments/admin/webhooks?status=held", headers=auth(staff, "admin")).json()
    assert [h["result"] for h in held] == [want]
    db.expire_all()
    assert ledger.balance(db, wallet[1]) == 0


@pytest.mark.parametrize("over", [{"amount_minor": 701}, {"currency": "EUR"}], ids=["too_large", "wrong_currency"])
def test_bad_refund_is_held_and_debits_nothing(client, db, wallet, over):
    c = _new_checkout(db, wallet)
    body, headers = _event(c)
    assert client.post(URL, content=body, headers=headers).json() == {"status": "paid"}
    body, headers = _event(c, "refunded", **over)
    assert client.post(URL, content=body, headers=headers).json() == {"status": "held_for_review"}
    db.expire_all()
    assert ledger.balance(db, wallet[1]) == 700 and db.get(Checkout, c["checkout_id"]).status == "paid"


def test_bad_signature_stores_nothing(client, db):
    body, _ = _signed({"id": "e", "kind": "paid", "ref": "r", "checkout_id": "c"})
    assert client.post(URL, content=body, headers={"x-fake-signature": "00"}).status_code == 400
    assert _rows(db) == []


def test_ignored_kinds_are_acknowledged(client, db):
    body, headers = _signed({"id": "e_ignored", "kind": "something_else"})
    assert client.post(URL, content=body, headers=headers).json() == {"status": "ignored"}
    assert [r.status for r in _rows(db)] == ["ignored"]


def test_staff_retry_of_dead_letter(client, db, wallet, make_user):
    body, headers = _signed({"id": "evt_orphan", "kind": "paid", "ref": "fake_cs_zzz", "checkout_id": "zzz",
                             "amount_minor": 700, "currency": "USD"})
    client.post(URL, content=body, headers=headers)
    inbox.process_pending(db, utcnow() + inbox.RETRY_WINDOW * 2)
    db.commit()
    (row,) = _rows(db)
    assert row.status == "dead"
    u, wid = wallet  # staff finds the checkout was created under this id (e.g. restored row)
    db.add(Checkout(id="zzz", wallet_id=wid, payer_user_id=u.id, amount_minor=700, currency="USD", method="card",
                    provider="fake", provider_ref="fake_cs_zzz"))
    db.commit()
    staff = make_user("Staff")
    out = client.post(f"/v1/payments/admin/webhooks/{row.id}/retry", headers=auth(staff, "admin")).json()
    assert out["status"] == "processed" and out["result"] == "paid"
    db.expire_all()
    assert ledger.balance(db, wid) == 700
