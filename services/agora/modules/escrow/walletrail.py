"""Group-wallet escrow settles on Agora's internal ledger, never through the card partner (Kimi audit C3).

Funding moves the deal total from the buyer group's wallet into a wallet owned by the deal (`pool` wallet
`escrow_deal:<deal id>`), as a balanced ledger transfer. Each settlement step is a transfer out of that wallet:
release -> seller's user wallet (net) + the escrow fee pool (`escrow_fees`); refund -> back to the group wallet.
Every ledger key is namespaced by the deal id, so a key can never touch another deal's or wallet's postings.
Invariant: the deal wallet's balance equals the sum of its unsettled milestone amounts.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from agora.core.errors import Conflict

from .models import EscrowDeal, EscrowPayout

FEE_POOL = "escrow_fees"


def _payments() -> Any:
    try:
        from agora.modules.payments import api as payments
    except ImportError as exc:
        raise Conflict("group wallets are not available yet") from exc
    if not hasattr(payments, "transfer_between_wallets"):
        raise Conflict("group wallets are not available yet")
    return payments


def _wallet(db: Session, kind: str, owner: str, currency: str) -> str:
    return _payments().get_or_create_wallet(db, kind, owner, currency)["wallet_id"]


def deal_wallet_id(db: Session, deal: EscrowDeal) -> str:
    return _wallet(db, "pool", f"escrow_deal:{deal.id}", deal.currency)


def group_wallet_id(db: Session, deal: EscrowDeal) -> str:
    return _wallet(db, "group", str(deal.buyer_group_id), deal.currency)


def _move(db: Session, src: str, dst: str, amount: int, memo: str, key: str) -> None:
    if amount <= 0:
        return
    if not _payments().transfer_between_wallets(db, src, dst, int(amount), memo[:200], key):
        raise Conflict("the group wallet does not hold enough funds")


def fund(db: Session, deal: EscrowDeal) -> str:
    """Group wallet -> the deal's escrow wallet, exactly the deal total. Idempotent (key per deal)."""
    escrow = deal_wallet_id(db, deal)
    _move(db, group_wallet_id(db, deal), escrow, deal.total_minor, f"escrow {deal.id}: {deal.title}",
          f"escrow:{deal.id}:fund")
    return escrow


def execute(db: Session, deal: EscrowDeal, row: EscrowPayout) -> str:
    """Apply one settlement step from the deal's escrow wallet. Same row again -> no second posting."""
    escrow, base = deal_wallet_id(db, deal), f"escrow:{deal.id}:{row.key}"
    if row.op == "refund":
        _move(db, escrow, group_wallet_id(db, deal), row.amount_minor, f"escrow {deal.id} refund", base + ":buyer")
    else:
        net = row.amount_minor - row.fee_minor
        _move(db, escrow, _wallet(db, "user", deal.seller_id, deal.currency), net, f"escrow {deal.id} release",
              base + ":seller")
        _move(db, escrow, _wallet(db, "pool", FEE_POOL, deal.currency), row.fee_minor, f"escrow {deal.id} fee",
              base + ":fee")
    return base


def balance(db: Session, deal: EscrowDeal) -> int:
    payments = _payments()
    return int(payments.wallet_balance(db, deal_wallet_id(db, deal)))
