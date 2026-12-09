"""Kimi Phase 0 item 5: the money inventory finds ambiguous state and never changes anything."""
import json

from sqlalchemy import func, select

from agora.core import sideeffects
from agora.core.db import Base
from agora.ops import money_inventory


def _counts(db) -> dict[str, int]:
    return {t.name: db.scalar(select(func.count()).select_from(t)) for t in Base.metadata.sorted_tables
            if t.name.startswith(("payments_", "escrow_", "governance_", "account_erasure", "core_side"))}


def test_inventory_finds_ambiguous_money_and_changes_nothing(launch, db, make_user, tmp_path):
    from agora.modules.escrow.models import EscrowDeal, EscrowMilestone, EscrowPayout
    from agora.modules.payments.models import Checkout, LedgerEntry, LedgerTransaction

    u = make_user("Buyer")
    db.add(Checkout(id="co-pending", wallet_id="w1", payer_user_id=u.id, amount_minor=500, method="card",
                    provider="stripe", provider_ref=""))
    db.add(Checkout(id="co-paid", wallet_id="w1", payer_user_id=u.id, amount_minor=900, method="card",
                    provider="stripe", provider_ref="cs_1", status="paid"))
    # C1 signature: the key the paid checkout relies on was consumed by a different operation
    db.add(LedgerTransaction(id="t1", idempotency_key="checkout:co-paid", kind="charge", amount_minor=100))
    db.add(LedgerEntry(transaction_id="t1", account="wallet:w1", wallet_id="w1", amount_minor=-100))
    db.add(LedgerEntry(transaction_id="t1", account="spend:x", amount_minor=50))  # unbalanced
    db.add(EscrowDeal(id="d1", created_by=u.id, seller_id="s", title="t", total_minor=1000, fee_bps=0,
                      state="funded", group_vote_id="nope"))
    db.add(EscrowMilestone(id="m1", deal_id="d1", position=0, amount_minor=1000, state="releasing"))
    db.add(EscrowPayout(deal_id="d1", milestone_id="m1", rail="card", op="release", key="k1", amount_minor=1000,
                        currency="USD", status="pending"))
    sideeffects.enqueue(db, "escrow.card_payout", {"payout_id": "p"}, key="hold-me")
    db.commit()
    before = _counts(db)

    out = tmp_path / "inv.json"
    assert money_inventory.main(["--out", str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["read_only"] is True and data["errors"] == {}
    assert [c["id"] for c in data["checkouts"]["pending_unknown_outcome"]] == ["co-pending"]
    assert data["ledger"]["idempotency_collisions"][0]["record_id"] == "co-paid"
    assert data["ledger"]["unbalanced_transactions"][0]["entries_sum"] == -50
    assert [d["id"] for d in data["escrow"]["deals_holding_or_moving_money"]] == ["d1"]
    assert data["escrow"]["milestones_releasing"][0]["id"] == "m1"
    assert data["escrow"]["payouts_unsettled"][0]["status"] == "pending"
    assert data["governance"]["deals_with_questionable_funding_vote"][0]["proposal_id"] == "nope"
    assert data["side_effects"]["money_pending_or_held"][0]["kind"] == "escrow.card_payout"
    assert "Buyer" not in out.read_text() and "user1@example.org" not in out.read_text()  # least data
    db.expire_all()
    assert _counts(db) == before  # nothing replayed, released or deleted
    assert db.scalar(select(sideeffects.SideEffect.attempts)) == 0
