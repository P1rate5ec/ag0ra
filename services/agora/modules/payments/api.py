"""Functions other modules (workspaces, escrow, ...) may call. Amounts are integer minor units.

Wallets record funds held by a licensed partner (Stripe) or the group's own BTCPay store; Agora holds no funds.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import checkout as _checkout
from . import ledger
from .killswitch import require_payments_open
from .ledger import IdempotencyConflict  # noqa: F401  (re-exported for callers)
from .models import Checkout, ContributionRequest, Wallet


def _process_webhook_inbox(db: Session, now: datetime | None = None) -> dict:
    from .inbox import process_pending

    return process_pending(db, now)


# Worker: retry pending provider webhooks (audit C5); dead-letters them after the retry window.
PERIODIC_JOBS = [("payments.process_webhook_inbox", _process_webhook_inbox, 60)]


def get_or_create_wallet(db: Session, owner_kind: str, owner_id: str, currency: str = "USD") -> dict:
    """owner_kind: "group" | "user" | "pool". Returns {"wallet_id","balance_minor","currency"}."""
    w = ledger.get_or_create(db, owner_kind, owner_id, currency)
    return {"wallet_id": w.id, "balance_minor": ledger.balance(db, w.id), "currency": w.currency}


def wallet_balance(db: Session, wallet_id: str) -> int:
    ledger.get_wallet(db, wallet_id)
    return ledger.balance(db, wallet_id)


def charge_wallet(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str,
                  operation: str | None = None) -> bool:
    """Record a payment out of the wallet. False if the balance is insufficient (nothing recorded).
    The SAME request again (key, wallet, amount, currency, memo, operation) -> True, no second charge.
    The key (or `operation`, "<type>:<id>": at most one charge per owning operation) reused for a different
    request -> IdempotencyConflict (HTTP 409), never a silent success. Namespace keys with your own ids.
    Non-positive or non-integer amounts -> HTTP 400 (BadRequest). HTTP 503 while the "payments" kill switch is on."""
    require_payments_open(db)
    ok = ledger.charge(db, wallet_id, amount_minor, memo, idempotency_key, operation=operation)
    if ok:
        from .service import check_wallet

        check_wallet(db, wallet_id)
    return ok


def charge_wallet_result(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str,
                         operation: str | None = None) -> dict:
    """charge_wallet with the evidence: {"ok", "replayed", "transaction_id", "entry_ids"}. On a replay the ids are
    the ORIGINAL balanced ledger rows of that charge; ok=False (no ids) if the balance is insufficient."""
    require_payments_open(db)
    res = ledger.charge_result(db, wallet_id, amount_minor, memo, idempotency_key, operation=operation)
    if res.ok and not res.replayed:
        from .service import check_wallet

        check_wallet(db, wallet_id)
    return res.as_dict()


def credit_wallet(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str,
                  source: str = "manual", operation: str | None = None) -> None:
    """Record funds arriving at the custodian for this wallet. Idempotent for the same request; the key reused
    for a different request (other wallet, amount, memo, ...) -> IdempotencyConflict (HTTP 409)."""
    ledger.credit(db, wallet_id, amount_minor, memo, idempotency_key, source=source, operation=operation)
    from .service import check_wallet

    check_wallet(db, wallet_id)


def transfer_between_wallets(db: Session, from_wallet_id: str, to_wallet_id: str, amount_minor: int, memo: str,
                             idempotency_key: str, operation: str | None = None) -> bool:
    """Move recorded funds between wallets (e.g. escrow or sponsor pool). False if insufficient.
    Same idempotency rules as charge_wallet. HTTP 503 while the "payments" kill switch is on."""
    require_payments_open(db)
    return ledger.transfer(db, from_wallet_id, to_wallet_id, amount_minor, memo, idempotency_key, operation=operation)


def create_checkout(db: Session, wallet_id: str, payer_user_id: str, amount_minor: int, method: str = "card") -> dict:
    """Start a hosted checkout (web only). Returns {"checkout_id","url","status",...}.
    The wallet is credited only when the provider's signed webhook says it was paid."""
    return _checkout.create_checkout(db, wallet_id, payer_user_id, amount_minor, method)


def set_low_balance(db: Session, wallet_id: str, threshold_minor: int, grace_days: int = 7) -> None:
    """Configure low-balance detection (workspaces: threshold = next monthly bill)."""
    from .service import set_low_balance as _set

    _set(db, wallet_id, threshold_minor, grace_days)


def export_user_data(db: Session, user_id: str) -> dict:
    """Everything payments holds about a user (GDPR export)."""
    wallets = db.execute(select(Wallet).where(Wallet.owner_kind == "user", Wallet.owner_id == user_id)).scalars().all()
    checkouts = db.execute(select(Checkout).where(Checkout.payer_user_id == user_id)).scalars().all()
    contribs = db.execute(select(ContributionRequest).where(
        or_(ContributionRequest.user_id == user_id, ContributionRequest.paid_by == user_id))).scalars().all()
    return {
        "wallets": [{**ledger.wallet_dict(db, w), "ledger": ledger.history(db, w.id, limit=500)} for w in wallets],
        "checkouts": [{k: v for k, v in _checkout.checkout_dict(c).items() if k != "url"}
                      | {"created_at": c.created_at.isoformat()} for c in checkouts],
        "contributions": [{"id": r.id, "group_id": r.group_id, "period": r.period, "amount_minor": r.amount_minor,
                           "status": r.status, "for_user": r.user_id == user_id, "paid_by_me": r.paid_by == user_id}
                          for r in contribs],
    }
