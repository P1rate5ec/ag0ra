import pytest
from fastapi import HTTPException

from agora.modules.payments import api, ledger


def test_credit_charge_balance(db):
    w = api.get_or_create_wallet(db, "group", "g1")
    assert w["balance_minor"] == 0 and w["currency"] == "USD"
    assert api.get_or_create_wallet(db, "group", "g1")["wallet_id"] == w["wallet_id"]
    api.credit_wallet(db, w["wallet_id"], 1000, "top", "k1")
    api.credit_wallet(db, w["wallet_id"], 1000, "top", "k1")  # replay
    assert api.wallet_balance(db, w["wallet_id"]) == 1000
    assert api.charge_wallet(db, w["wallet_id"], 400, "bill", "c1") is True
    assert api.charge_wallet(db, w["wallet_id"], 400, "bill", "c1") is True  # replay, no double charge
    assert api.wallet_balance(db, w["wallet_id"]) == 600
    assert api.charge_wallet(db, w["wallet_id"], 601, "bill", "c2") is False
    assert api.wallet_balance(db, w["wallet_id"]) == 600
    assert api.charge_wallet(db, w["wallet_id"], 600, "bill", "c2") is True  # insufficient attempt not recorded
    assert api.wallet_balance(db, w["wallet_id"]) == 0


@pytest.mark.parametrize("amount", [0, -1, -500, 1.5, 10.0, "10", True, None])
def test_bad_amounts_refused(db, amount):
    w = api.get_or_create_wallet(db, "user", "u1")
    with pytest.raises(HTTPException):
        api.credit_wallet(db, w["wallet_id"], amount, "x", "k")
    with pytest.raises(HTTPException):
        api.charge_wallet(db, w["wallet_id"], amount, "x", "k2")
    assert api.wallet_balance(db, w["wallet_id"]) == 0


def test_idempotency_conflict(db):
    w = api.get_or_create_wallet(db, "user", "u1")["wallet_id"]
    api.credit_wallet(db, w, 500, "x", "same")
    with pytest.raises(ledger.IdempotencyConflict):
        api.credit_wallet(db, w, 501, "x", "same")
    # Keys are namespaced per operation kind and wallet (Kimi C1): a charge with the credit's key is its own operation.
    assert api.charge_wallet(db, w, 500, "x", "same") is True
    assert api.charge_wallet(db, w, 500, "x", "same") is True  # replay
    assert api.wallet_balance(db, w) == 0


def test_entries_balance_to_zero(db):
    from sqlalchemy import func, select

    from agora.modules.payments.models import LedgerEntry

    w = api.get_or_create_wallet(db, "user", "u1")["wallet_id"]
    api.credit_wallet(db, w, 999, "x", "a")
    api.charge_wallet(db, w, 333, "x", "b")
    assert db.execute(select(func.sum(LedgerEntry.amount_minor))).scalar_one() == 0
