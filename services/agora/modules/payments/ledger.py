"""Double-entry ledger. Balances are derived from entries; entries are append-only.

Concurrency: every write first bumps `payments_wallets.version` with an UPDATE. That takes a row lock
on Postgres and the database write lock on SQLite, so two concurrent charges on one wallet serialise
and the second sees the first's entries before it checks the balance.
"""
from __future__ import annotations

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, NotFound

from .models import LedgerEntry, LedgerTransaction, Wallet

OWNER_KINDS = {"group", "user", "pool"}
POOL_OWNER_ID = "pay_it_forward"


class IdempotencyConflict(ValueError):
    """The idempotency key was already used for a different operation or amount."""


def _check_amount(amount_minor: int) -> int:
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        raise BadRequest("amount_minor must be an integer number of minor units")
    if amount_minor <= 0:
        raise BadRequest("amount_minor must be positive")
    return amount_minor


def _check_key(key: str) -> str:
    if not key or not isinstance(key, str) or len(key) > 200:
        raise BadRequest("idempotency_key is required (1..200 chars)")
    return key


def wallet_account(wallet_id: str) -> str:
    return f"wallet:{wallet_id}"


def get_wallet(db: Session, wallet_id: str) -> Wallet:
    w = db.get(Wallet, wallet_id)
    if w is None:
        raise NotFound("wallet not found")
    return w


def get_or_create(db: Session, owner_kind: str, owner_id: str, currency: str = "USD", custodian: str | None = None) -> Wallet:
    if owner_kind not in OWNER_KINDS:
        raise BadRequest("owner_kind must be group, user or pool")
    currency = currency.upper()
    stmt = select(Wallet).where(Wallet.owner_kind == owner_kind, Wallet.owner_id == owner_id, Wallet.currency == currency)
    w = db.execute(stmt).scalar_one_or_none()
    if w is not None:
        return w
    if custodian is None:
        from .providers import default_custodian

        custodian = default_custodian(currency)
    w = Wallet(owner_kind=owner_kind, owner_id=owner_id, currency=currency, custodian=custodian)
    try:
        with db.begin_nested():
            db.add(w)
            db.flush()
    except IntegrityError:
        w = db.execute(stmt).scalar_one()
    return w


def balance(db: Session, wallet_id: str) -> int:
    total = db.execute(
        select(func.coalesce(func.sum(LedgerEntry.amount_minor), 0)).where(LedgerEntry.account == wallet_account(wallet_id))
    ).scalar_one()
    return int(total)


def _lock(db: Session, wallet_id: str) -> Wallet:
    res = db.execute(update(Wallet).where(Wallet.id == wallet_id).values(version=Wallet.version + 1))
    if res.rowcount == 0:
        raise NotFound("wallet not found")
    w = db.get(Wallet, wallet_id)
    assert w is not None
    db.refresh(w)
    return w


def _existing(db: Session, key: str) -> LedgerTransaction | None:
    return db.execute(select(LedgerTransaction).where(LedgerTransaction.idempotency_key == key)).scalar_one_or_none()


def _same(txn: LedgerTransaction, kind: str, amount: int) -> None:
    if txn.kind != kind or txn.amount_minor != amount:
        raise IdempotencyConflict(f"idempotency key reused for a different operation ({txn.kind} {txn.amount_minor})")


def _post(db: Session, key: str, kind: str, amount: int, currency: str, memo: str, source: str,
          lines: list[tuple[str, str | None, int]]) -> LedgerTransaction:
    assert sum(line[2] for line in lines) == 0, "unbalanced posting"
    txn = LedgerTransaction(idempotency_key=key, kind=kind, amount_minor=amount, currency=currency,
                            memo=memo[:500], source=source[:32])
    db.add(txn)
    db.flush()
    for account, wallet_id, amt in lines:
        db.add(LedgerEntry(transaction_id=txn.id, account=account[:120], wallet_id=wallet_id, amount_minor=amt,
                           currency=currency, memo=memo[:500]))
    db.flush()
    return txn


def credit(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str, source: str = "manual") -> bool:
    """Record money arriving at the custodian for this wallet. Returns False if the key was already applied."""
    amount = _check_amount(amount_minor)
    key = _check_key(idempotency_key)
    w = _lock(db, wallet_id)
    prior = _existing(db, key)
    if prior is not None:
        _same(prior, "credit", amount)
        return False
    _post(db, key, "credit", amount, w.currency, memo, source,
          [(wallet_account(w.id), w.id, amount), (f"external:{source}", None, -amount)])
    return True


def charge(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str, spend_account: str = "spend:general") -> bool:
    """Record a payment out of the wallet. False (and nothing recorded) if the balance is insufficient.

    A repeated key returns True without charging again (the earlier charge stands).
    """
    amount = _check_amount(amount_minor)
    key = _check_key(idempotency_key)
    w = _lock(db, wallet_id)
    prior = _existing(db, key)
    if prior is not None:
        _same(prior, "charge", amount)
        return True
    if balance(db, w.id) < amount:
        return False
    _post(db, key, "charge", amount, w.currency, memo, "wallet",
          [(wallet_account(w.id), w.id, -amount), (spend_account, None, amount)])
    return True


def refund_debit(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str, source: str) -> bool:
    """Record money the custodian already returned to the payer. Allowed to go negative: it reflects reality."""
    amount = _check_amount(amount_minor)
    key = _check_key(idempotency_key)
    w = _lock(db, wallet_id)
    prior = _existing(db, key)
    if prior is not None:
        _same(prior, "refund", amount)
        return False
    _post(db, key, "refund", amount, w.currency, memo, source,
          [(wallet_account(w.id), w.id, -amount), (f"external:{source}", None, amount)])
    return True


def transfer(db: Session, from_wallet_id: str, to_wallet_id: str, amount_minor: int, memo: str, idempotency_key: str) -> bool:
    """Move recorded funds between two wallets of the same currency (sponsor pools). False if insufficient."""
    amount = _check_amount(amount_minor)
    key = _check_key(idempotency_key)
    if from_wallet_id == to_wallet_id:
        raise BadRequest("cannot transfer to the same wallet")
    # Lock in a stable order to avoid deadlocks.
    first, second = sorted([from_wallet_id, to_wallet_id])
    wa, wb = _lock(db, first), _lock(db, second)
    src, dst = (wa, wb) if wa.id == from_wallet_id else (wb, wa)
    if src.currency != dst.currency:
        raise BadRequest("currency mismatch")
    prior = _existing(db, key)
    if prior is not None:
        _same(prior, "transfer", amount)
        return True
    if balance(db, src.id) < amount:
        return False
    _post(db, key, "transfer", amount, src.currency, memo, "transfer",
          [(wallet_account(src.id), src.id, -amount), (wallet_account(dst.id), dst.id, amount)])
    return True


def history(db: Session, wallet_id: str, limit: int = 100) -> list[dict]:
    rows = db.execute(
        select(LedgerEntry, LedgerTransaction).join(LedgerTransaction, LedgerTransaction.id == LedgerEntry.transaction_id)
        .where(LedgerEntry.account == wallet_account(wallet_id))
        .order_by(LedgerEntry.created_at.desc(), LedgerEntry.id).limit(min(max(limit, 1), 500))
    ).all()
    return [{"entry_id": e.id, "transaction_id": t.id, "kind": t.kind, "amount_minor": e.amount_minor,
             "currency": e.currency, "memo": e.memo, "source": t.source, "created_at": e.created_at.isoformat()}
            for e, t in rows]


def wallet_dict(db: Session, w: Wallet) -> dict:
    return {"wallet_id": w.id, "balance_minor": balance(db, w.id), "currency": w.currency,
            "owner_kind": w.owner_kind, "owner_id": w.owner_id, "custodian": w.custodian,
            "low_threshold_minor": w.low_threshold_minor, "grace_days": w.grace_days,
            "low_since": w.low_since.isoformat() if w.low_since else None}
