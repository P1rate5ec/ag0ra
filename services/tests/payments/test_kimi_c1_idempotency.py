"""Kimi audit C1: an idempotency key is replayed only for the identical request; anything else is a 409.

Includes Kimi reproduction #1 (cross-wallet key reuse), converted to assert the fixed invariant.
"""
import pytest
from sqlalchemy import func, select

from agora.core.errors import Conflict
from agora.modules.payments import api, ledger
from agora.modules.payments.models import LedgerEntry, LedgerTransaction


def _w(db, owner, currency="USD"):
    return ledger.get_or_create(db, "user", owner, currency).id


def _txns(db):
    return db.execute(select(func.count()).select_from(LedgerTransaction)).scalar_one()


def _entries(db, txn_id):
    return db.execute(select(LedgerEntry).where(LedgerEntry.transaction_id == txn_id)).scalars().all()


def test_repro1_cross_wallet_key_is_its_own_operation_with_its_own_entries(db):
    """Reproduction #1 fixed: the same caller key on another wallet is a separate namespace. Wallet 2 is credited
    by its OWN balanced transaction; it is neither silently skipped nor satisfied by wallet 1's posting."""
    w1, w2 = _w(db, "u1"), _w(db, "u2")
    db.commit()
    first = ledger.credit_result(db, w1, 1000, "test", "shared-key")
    second = ledger.credit_result(db, w2, 1000, "test", "shared-key")
    assert not first.replayed and not second.replayed and first.transaction_id != second.transaction_id
    assert ledger.balance(db, w1) == 1000 and ledger.balance(db, w2) == 1000
    for res, w in ((first, w1), (second, w2)):
        rows = _entries(db, res.transaction_id)
        assert sum(e.amount_minor for e in rows) == 0 and {e.wallet_id for e in rows} == {w, None}
        assert sorted(e.id for e in rows) == sorted(res.entry_ids)
    assert ledger.credit(db, w2, 1000, "test", "shared-key") is False  # replay inside wallet 2's scope
    with pytest.raises(ledger.IdempotencyConflict) as exc:
        ledger.credit(db, w2, 999, "test", "shared-key")
    assert exc.value.status_code == 409 and isinstance(exc.value, Conflict) and isinstance(exc.value, ValueError)
    assert ledger.balance(db, w2) == 1000


def test_charge_key_reused_on_other_wallet_never_reports_success(db):
    """The C1 failure: wallet B 'charged' True on wallet A's transaction although B has no money."""
    a, b = _w(db, "a"), _w(db, "b")
    ledger.credit(db, a, 500, "top", "top-a")
    assert api.charge_wallet(db, a, 500, "escrow deal-A", "fund-x") is True
    out = api.charge_wallet_result(db, b, 500, "escrow deal-A", "fund-x")
    assert out == {"ok": False, "replayed": False, "transaction_id": None, "entry_ids": []}
    assert api.charge_wallet(db, b, 500, "escrow deal-A", "fund-x") is False
    assert ledger.balance(db, b) == 0 and ledger.balance(db, a) == 0


def test_replay_returns_the_original_ledger_rows(db):
    w = _w(db, "u")
    ledger.credit(db, w, 1000, "top", "c")
    first = api.charge_wallet_result(db, w, 300, "bill", "ch")
    again = api.charge_wallet_result(db, w, 300, "bill", "ch")
    assert first["ok"] and not first["replayed"] and again["ok"] and again["replayed"]
    assert again["transaction_id"] == first["transaction_id"] and again["entry_ids"] == first["entry_ids"]
    assert len(first["entry_ids"]) == 2 and ledger.balance(db, w) == 700


def test_same_wallet_other_deal_same_key_conflicts(db):
    """Escrow memo names the deal: deal B reusing deal A's key on the same group wallet is a different request."""
    g = ledger.get_or_create(db, "group", "g1").id
    ledger.credit(db, g, 1000, "top", "top-g")
    assert api.charge_wallet(db, g, 100, "escrow dealA: t", "reuse-me") is True
    with pytest.raises(ledger.IdempotencyConflict):
        api.charge_wallet(db, g, 100, "escrow dealB: t", "reuse-me")
    assert ledger.balance(db, g) == 900


@pytest.mark.parametrize("change", ["amount", "memo", "currency", "spend", "operation"])
def test_any_difference_in_the_request_conflicts(db, change):
    w = _w(db, "u")
    eur = _w(db, "u", "EUR")
    ledger.credit(db, w, 1000, "top", "t1")
    ledger.credit(db, eur, 1000, "top", "t2")
    assert ledger.charge(db, w, 100, "m", "k", operation="survey:1") is True
    before = _txns(db)
    with pytest.raises(ledger.IdempotencyConflict):
        if change == "amount":
            ledger.charge(db, w, 101, "m", "k", operation="survey:1")
        elif change == "currency":
            ledger.charge(db, eur, 100, "m", "k", operation="survey:1")
        elif change == "memo":
            ledger.charge(db, w, 100, "other memo", "k", operation="survey:1")
        elif change == "spend":
            ledger.charge(db, w, 100, "m", "k", spend_account="spend:other", operation="survey:1")
        else:
            ledger.charge(db, w, 100, "m", "k", operation="survey:2")
    assert _txns(db) == before and ledger.balance(db, w) == 900


def test_identical_replay_returns_original_result_without_moving_money_again(db):
    w, w2 = _w(db, "u"), _w(db, "v")
    assert ledger.credit(db, w, 1000, "top", "c") is True
    assert ledger.credit(db, w, 1000, "top", "c") is False
    assert ledger.charge(db, w, 300, "bill", "ch") is True
    assert ledger.charge(db, w, 300, "bill", "ch") is True
    assert ledger.transfer(db, w, w2, 200, "gift", "tr") is True
    assert ledger.transfer(db, w, w2, 200, "gift", "tr") is True
    w3 = _w(db, "x")
    with pytest.raises(ledger.IdempotencyConflict):
        ledger.transfer(db, w, w3, 200, "gift", "tr")  # same paying wallet + key, other destination
    assert (ledger.balance(db, w), ledger.balance(db, w2), ledger.balance(db, w3)) == (500, 200, 0)


def test_key_namespace_is_per_kind_and_wallet(db):
    w, w2 = _w(db, "u"), _w(db, "v")
    ledger.credit(db, w, 1000, "top", "k")
    assert ledger.charge(db, w, 100, "m", "k") is True  # a charge is another operation kind: own namespace
    assert ledger.transfer(db, w2, w, 50, "m", "k") is False  # w2's transfer scope; w2 has no funds
    assert ledger.balance(db, w) == 900
    scopes = set(db.execute(select(LedgerTransaction.scope).where(LedgerTransaction.idempotency_key == "k")).scalars())
    assert scopes == {f"credit:{w}", f"charge:{w}"}


def test_one_operation_has_one_transaction_whatever_the_key(db):
    w = _w(db, "u")
    ledger.credit(db, w, 1000, "top", "c")
    assert ledger.charge(db, w, 100, "m", "k1", operation="escrow_deal:D") is True
    assert ledger.charge(db, w, 100, "m", "k2", operation="escrow_deal:D") is True  # same request: replay
    with pytest.raises(ledger.IdempotencyConflict):
        ledger.charge(db, w, 999, "m", "k3", operation="escrow_deal:D")
    assert ledger.balance(db, w) == 900


def test_replay_requires_posted_entries(db):
    """A stored transaction without its entries is not proof money moved: never replayed as success."""
    w = _w(db, "u")
    ledger.credit(db, w, 1000, "top", "c")
    ledger.charge(db, w, 100, "m", "k")
    txn = db.execute(select(LedgerTransaction).where(LedgerTransaction.idempotency_key == "k")).scalar_one()
    for e in db.execute(select(LedgerEntry).where(LedgerEntry.transaction_id == txn.id)).scalars():
        db.delete(e)
    db.flush()
    with pytest.raises(ledger.IdempotencyConflict):
        ledger.charge(db, w, 100, "m", "k")


def test_legacy_rows_without_fingerprint_still_replay_by_their_entries(db):
    w = _w(db, "u")
    ledger.credit(db, w, 1000, "top", "c")
    txn = db.execute(select(LedgerTransaction).where(LedgerTransaction.idempotency_key == "c")).scalar_one()
    txn.fingerprint = ""  # as written before the migration
    db.flush()
    assert ledger.credit(db, w, 1000, "top", "c") is False
    with pytest.raises(ledger.IdempotencyConflict):
        ledger.credit(db, w, 1001, "top", "c")


def test_pool_cover_scoped_to_contribution(db):
    pool, w = ledger.get_or_create(db, "pool", ledger.POOL_OWNER_ID).id, _w(db, "u")
    ledger.credit(db, pool, 500, "donation", "d")
    assert ledger.transfer(db, pool, w, 100, "pay-it-forward pool", "pool:r1", operation="contribution:r1") is True
    with pytest.raises(ledger.IdempotencyConflict):
        ledger.transfer(db, pool, w, 200, "pay-it-forward pool", "pool:r1b", operation="contribution:r1")
    assert ledger.balance(db, pool) == 400


def test_c1_escrow_deal_b_reusing_deal_a_key_is_not_funded(db, make_user, monkeypatch):
    """Kimi C1 concrete failure end to end: group deal B funded with deal A's key must not be recorded funded."""
    import sys
    import types

    from agora.core.groups import create_group
    from agora.modules.escrow import api as escrow_api
    from agora.modules.escrow import service

    admin, seller = make_user(), make_user()
    group = create_group(db, "Lab", admin.id)
    # Each deal has its own passed escrow_fund vote on its exact terms (Kimi C2, escrow/fundingvote.py; merged after
    # this test was written), so only the reused idempotency key can stop deal B.
    votes: dict[str, dict] = {}
    gov = types.ModuleType("agora.modules.governance.api")
    gov.vote_result = lambda db, vid: votes[vid]
    pkg = sys.modules.get("agora.modules.governance") or types.ModuleType("agora.modules.governance")
    monkeypatch.setitem(sys.modules, "agora.modules.governance", pkg)
    monkeypatch.setitem(sys.modules, "agora.modules.governance.api", gov)
    monkeypatch.setattr(pkg, "api", gov, raising=False)
    deals = []
    for title in ("A", "B"):
        did = escrow_api.create_deal(db, admin.id, seller.id, title, [{"amount_minor": 400}],
                                     buyer_group_id=group.id)["id"]
        service.propose(db, did, admin.id)
        service.sign(db, did, admin.id)
        service.sign(db, did, seller.id)
        deals.append(did)
    from agora.modules.escrow import fundingvote

    for i, did in enumerate(deals):
        votes[f"v{i}"] = {"passed": True, "group_id": group.id, "action": fundingvote.ACTION,
                          "payload": fundingvote.funding_terms(db, service.get_deal(db, did))}
    wallet = api.get_or_create_wallet(db, "group", group.id)["wallet_id"]
    api.credit_wallet(db, wallet, 500, "top up", "topup-1")
    assert service.fund(db, deals[0], admin.id, vote_id="v0", idem_key="x")["state"] == "funded"
    # The reused key is NOT a replay of deal A's funding (before the fix: B recorded funded, no money moved): B is its
    # own operation and needs its own 400, which the wallet does not hold.
    with pytest.raises(Conflict, match="enough funds"):
        service.fund(db, deals[1], admin.id, vote_id="v1", idem_key="x")
    assert service.get_deal(db, deals[1]).state != "funded" and api.wallet_balance(db, wallet) == 100
    # With the money there, the same key funds B for real: its own ledger movement.
    api.credit_wallet(db, wallet, 300, "top up", "topup-2")
    assert service.fund(db, deals[1], admin.id, vote_id="v1", idem_key="x")["state"] == "funded"
    assert api.wallet_balance(db, wallet) == 0
