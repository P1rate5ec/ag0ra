"""Kimi audit C1 + C5 on real Postgres: parallel same-key ledger operations, and webhooks racing checkout
creation and each other. Real threads, separate sessions, a Barrier to start them together."""
import os
import threading

import pytest
from sqlalchemy import func, select

from agora.core.db import session_factory
from agora.core.models import EventLog
from agora.modules.payments import checkout as co
from agora.modules.payments import inbox, ledger
from agora.modules.payments.models import Checkout, LedgerEntry, LedgerTransaction, WebhookInbox
from agora.modules.payments.providers import get_provider

pytestmark = pytest.mark.skipif(not os.environ.get("AGORA_TEST_DATABASE_URL", "").startswith("postgresql"),
                                reason="needs Postgres")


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


def _wallets(db, n, funded=0):
    ids = [ledger.get_or_create(db, "user", f"u{i}").id for i in range(n)]
    for i, w in enumerate(ids):
        if funded:
            ledger.credit(db, w, funded, "top", f"seed-{i}")
    db.commit()
    return ids


def _count(model, *where):
    with session_factory()() as s:
        return s.execute(select(func.count()).select_from(model).where(*where)).scalar_one()


def _bal(w):
    with session_factory()() as s:
        return ledger.balance(s, w)


def test_parallel_same_key_same_wallet_charges_once(db):
    (w,) = _wallets(db, 1, funded=1000)
    out = _race(8, lambda s, i: ledger.charge_result(s, w, 300, "bill", "same-key"))
    assert all(isinstance(o, ledger.Posting) and o.ok for o in out), out
    assert sum(not o.replayed for o in out) == 1  # exactly one posted; the rest replay it
    assert len({o.transaction_id for o in out}) == 1 and all(len(o.entry_ids) == 2 for o in out)
    assert _bal(w) == 700 and _count(LedgerTransaction, LedgerTransaction.idempotency_key == "same-key") == 1


def test_parallel_same_key_same_wallet_different_amounts_one_wins(db):
    (w,) = _wallets(db, 1, funded=1000)
    out = _race(5, lambda s, i: ledger.charge(s, w, 100 + i, "bill", "k"))
    assert out.count(True) == 1 and sum(isinstance(o, ledger.IdempotencyConflict) for o in out) == 4, out
    assert 896 <= _bal(w) <= 900 and _count(LedgerTransaction, LedgerTransaction.idempotency_key == "k") == 1


def test_parallel_same_key_across_wallets_each_its_own_balanced_charge(db):
    ws = _wallets(db, 6, funded=500)
    out = _race(6, lambda s, i: ledger.charge_result(s, ws[i], 500, "escrow deal", "shared"))
    assert all(isinstance(o, ledger.Posting) and o.ok and not o.replayed for o in out), out
    assert len({o.transaction_id for o in out}) == 6
    assert [_bal(w) for w in ws] == [0] * 6
    with session_factory()() as s:
        scopes = s.execute(select(LedgerTransaction.scope).where(LedgerTransaction.idempotency_key == "shared"))
        assert sorted(scopes.scalars()) == sorted(f"charge:{w}" for w in ws)
        sums = s.execute(select(LedgerEntry.transaction_id, func.sum(LedgerEntry.amount_minor))
                         .group_by(LedgerEntry.transaction_id)).all()
        assert sums and all(total == 0 for _t, total in sums)  # every posting balanced


def test_parallel_same_key_credit_across_wallets(db):
    ws = _wallets(db, 5)
    out = _race(5, lambda s, i: ledger.credit(s, ws[i], 1000, "test", "shared-key"))
    assert out == [True] * 5, out
    assert [_bal(w) for w in ws] == [1000] * 5


def test_parallel_one_operation_different_keys_one_transaction(db):
    (w,) = _wallets(db, 1, funded=1000)
    out = _race(6, lambda s, i: ledger.charge(s, w, 100, "deal D", f"client-{i}", operation="escrow_deal:D"))
    assert out == [True] * 6, out
    assert _bal(w) == 900 and _count(LedgerTransaction, LedgerTransaction.operation == "escrow_deal:D") == 1


def test_parallel_same_operation_conflicting_amounts(db):
    (w,) = _wallets(db, 1, funded=1000)
    out = _race(4, lambda s, i: ledger.charge(s, w, 100 + i, "deal E", f"k-{i}", operation="escrow_deal:E"))
    assert out.count(True) == 1 and sum(isinstance(o, ledger.IdempotencyConflict) for o in out) == 3, out
    assert 896 <= _bal(w) <= 900


def _deliver(s, provider, body, headers):
    row = inbox.store(s, "fake", body, headers)
    s.commit()  # as the route does: durable before processing
    row = inbox.process(s, row.id)
    s.commit()
    return inbox.response(row)


def test_webhook_racing_uncommitted_checkout_is_not_lost(db, make_user):
    u = make_user("Payer")
    (w,) = _wallets(db, 1)
    fake = get_provider("fake")
    created, answered = threading.Event(), threading.Event()
    result: dict = {}

    def creator():
        s = session_factory()()
        try:
            result["c"] = co.create_checkout(s, w, u.id, 1200, "card")  # flushed, NOT committed
            created.set()
            answered.wait(30)  # the provider's webhook is answered while this transaction is still open
            s.commit()  # after_commit: payments.reconcile_checkout applies the stored event
        finally:
            s.close()

    def provider_webhook():
        created.wait(30)
        ref = result["c"]["url"].rsplit("/", 1)[-1]
        body, headers = fake.make_webhook(ref)
        s = session_factory()()
        try:
            result["first"] = _deliver(s, fake, body, headers)
        finally:
            s.close()
            answered.set()

    ts = [threading.Thread(target=creator), threading.Thread(target=provider_webhook)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert result["first"][0] == 503  # never acknowledged while the checkout was invisible
    cid = result["c"]["checkout_id"]
    with session_factory()() as s:
        row = s.execute(select(WebhookInbox)).scalar_one()
        assert (row.status, row.result) == ("processed", "paid")
        assert s.get(Checkout, cid).status == "paid"
    assert _bal(w) == 1200 and _count(LedgerTransaction, LedgerTransaction.kind == "credit") == 1


def test_concurrent_duplicate_and_distinct_paid_webhooks_credit_once(db, make_user):
    u = make_user("Payer")
    (w,) = _wallets(db, 1)
    c = co.create_checkout(db, w, u.id, 800, "card")
    db.commit()
    fake = get_provider("fake")
    ref = c["url"].rsplit("/", 1)[-1]
    deliveries = [fake.make_webhook(ref, event_id="evt_dup") for _ in range(4)]
    deliveries += [fake.make_webhook(ref, event_id=f"evt_other_{i}") for i in range(4)]
    out = _race(8, lambda s, i: _deliver(s, fake, *deliveries[i]))
    assert all(o == (200, {"status": "paid"}) for o in out), out
    assert _bal(w) == 800 and _count(LedgerTransaction, LedgerTransaction.kind == "credit") == 1
    assert _count(WebhookInbox) == 5
    assert _count(EventLog, EventLog.type == "payments.topup_paid") == 1


def test_checkout_rolled_back_after_provider_call_never_credits(db, make_user):
    """DB commit failure after the provider checkout exists: the paid webhook is kept, never acknowledged while
    pending, never credits a wallet, and ends as a staff-visible dead letter."""
    from datetime import timedelta

    from agora.core.ids import utcnow

    u = make_user("Payer")
    (w,) = _wallets(db, 1)
    fake = get_provider("fake")
    s = session_factory()()
    c = co.create_checkout(s, w, u.id, 500, "card")
    body, headers = fake.make_webhook(c["url"].rsplit("/", 1)[-1])
    s2 = session_factory()()
    try:
        assert _deliver(s2, fake, body, headers)[0] == 503
    finally:
        s2.close()
    s.rollback()  # the creating request failed to commit
    s.close()
    with session_factory()() as s3:
        out = inbox.process_pending(s3, utcnow() + inbox.RETRY_WINDOW + timedelta(minutes=1))
        s3.commit()
    assert out.get("dead") == 1 and _bal(w) == 0 and _count(LedgerTransaction, LedgerTransaction.kind == "credit") == 0
    assert _count(WebhookInbox, WebhookInbox.status == "dead") == 1


def test_crash_after_store_is_recovered_by_parallel_workers_exactly_once(db, make_user):
    """The process dies after committing the inbox row and before applying it; several workers then race."""
    u = make_user("Payer")
    (w,) = _wallets(db, 1)
    c = co.create_checkout(db, w, u.id, 650, "card")
    db.commit()
    fake = get_provider("fake")
    body, headers = fake.make_webhook(c["url"].rsplit("/", 1)[-1])
    with session_factory()() as s:
        inbox.store(s, "fake", body, headers)
        s.commit()  # ... crash here: never processed, never answered
    out = _race(4, lambda s, i: inbox.process_pending(s))
    assert all(isinstance(o, dict) for o in out), out
    assert _bal(w) == 650 and _count(LedgerTransaction, LedgerTransaction.kind == "credit") == 1
    assert _count(WebhookInbox, WebhookInbox.status == "processed") == 1
    assert _count(EventLog, EventLog.type == "payments.topup_paid") == 1
