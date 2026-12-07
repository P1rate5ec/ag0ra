import random

import pytest
from fastapi import HTTPException

from agora.core import groups
from agora.modules.payments import api, splits


def test_allocate_exact_and_largest_remainder():
    assert splits.allocate(100, [1, 1, 1]) == [34, 33, 33]
    assert splits.allocate(1000, [3333, 3333, 3334]) == [333, 333, 334]
    assert splits.allocate(1, [1, 1, 1]) == [1, 0, 0]
    assert splits.allocate(0, [1, 2]) == [0, 0]
    assert splits.allocate(10, [5000, 5000]) == [5, 5]
    # remainders 0.6/0.4 -> the larger remainder gets the extra cent
    assert splits.allocate(5, [6000, 4000]) == [3, 2]
    assert splits.allocate(7, [1, 2, 4]) == [1, 2, 4]


def test_allocate_property_random():
    rnd = random.Random(42)
    for _ in range(2000):
        n = rnd.randint(1, 12)
        weights = [rnd.randint(0, 10_000) for _ in range(n)]
        if sum(weights) == 0:
            weights[0] = 1
        total = rnd.randint(0, 10**9)
        out = splits.allocate(total, weights)
        assert sum(out) == total
        wsum = sum(weights)
        for o, w in zip(out, weights, strict=True):
            exact = total * w / wsum
            assert abs(o - exact) < 1 + 1e-6
            assert o >= 0


@pytest.mark.parametrize("total,weights", [(-1, [1]), (10, []), (10, [0, 0]), (10, [-1, 2]), (1.5, [1]), (10, [1.5])])
def test_allocate_rejects(total, weights):
    with pytest.raises(HTTPException):
        splits.allocate(total, weights)


def _group(db, make_user, n=3):
    users = [make_user() for _ in range(n)]
    g = groups.create_group(db, "G", users[0].id, [u.id for u in users[1:]])
    db.commit()
    return g, users


def test_plan_modes_and_validation(db, make_user):
    g, (a, b, c) = _group(db, make_user)
    eq = splits.create_plan(db, g.id, a.id, "equal", 1000)
    assert sorted(splits.plan_amounts(db, eq).values()) == [333, 333, 334]
    assert sum(splits.plan_amounts(db, eq).values()) == 1000
    one = splits.create_plan(db, g.id, a.id, "single", 999, payer_user_id=b.id)
    assert splits.plan_amounts(db, one) == {b.id: 999}
    cu = splits.create_plan(db, g.id, a.id, "custom", 1001, shares_bps={a.id: 5000, b.id: 2500, c.id: 2500})
    amts = splits.plan_amounts(db, cu)
    assert sum(amts.values()) == 1001 and amts[a.id] in (500, 501)
    for bad in [{a.id: 5000, b.id: 4999}, {a.id: 10000, "stranger": 0}, {a.id: 5000, "stranger": 5000}, {a.id: 10000.0}]:
        with pytest.raises(HTTPException):
            splits.create_plan(db, g.id, a.id, "custom", 1000, shares_bps=bad)
    with pytest.raises(HTTPException):
        splits.create_plan(db, g.id, a.id, "single", 1000, payer_user_id="stranger")
    with pytest.raises(HTTPException):
        splits.create_plan(db, g.id, a.id, "equal", -5)


def test_open_period_idempotent_and_pool(db, make_user):
    g, (a, _b, _c) = _group(db, make_user)
    plan = splits.create_plan(db, g.id, a.id, "equal", 900)
    assert splits.open_period(db, plan, "2026-12") == 3
    assert splits.open_period(db, plan, "2026-12") == 0
    rows = splits.contributions(db, g.id, "2026-12")
    assert sum(r.amount_minor for r in rows) == 900
    pool = api.get_or_create_wallet(db, "pool", "pay_it_forward")["wallet_id"]
    assert splits.cover_from_pool(db, rows[0].id, pool) is False  # empty pool
    api.credit_wallet(db, pool, 500, "donation", "don1")
    assert splits.cover_from_pool(db, rows[0].id, pool) is True
    assert rows[0].status == "paid" and rows[0].paid_by == "pool"
    assert api.wallet_balance(db, pool) == 200
    assert api.wallet_balance(db, plan.wallet_id) == 300
    assert splits.send_reminders(db, "2026-12") == 2
