"""Double-entry ledger. Balances are derived from entries; entries are append-only.

Concurrency: every write first bumps `payments_wallets.version` with an UPDATE. That takes a row lock
on Postgres and the database write lock on SQLite, so two concurrent charges on one wallet serialise
and the second sees the first's entries before it checks the balance.

Idempotency (Kimi audit C1): keys live in a namespace per operation kind and wallet (`scope` = "<kind>:<wallet id>",
the paying wallet for a transfer), so the same caller key on two wallets is two independent operations and can never
stand in for each other. Within a scope a key is replayed only for the SAME request. Every transaction stores a fingerprint
of the complete request (kind, currency, amount, memo, every posted line = source and destination accounts, and
the optional owning `operation`). A replay recomputes the fingerprint from the stored transaction's own ledger
entries (so a replay is only reported when money really moved for that request) and compares it with the new
request; any difference raises IdempotencyConflict (HTTP 409), never a silent "already done". `operation`
("<type>:<id>", e.g. "checkout:<id>") is unique per kind: one owning operation has at most one transaction of a
kind, whatever key a retry uses. Concurrent inserts of one key or operation are caught by the unique indexes
and resolved the same way (replay or 409).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from agora.core.errors import BadRequest, Conflict, NotFound

from .models import LedgerEntry, LedgerTransaction, Wallet

Line = tuple[str, str | None, int]  # (account, wallet_id, signed amount)

OWNER_KINDS = {"group", "user", "pool"}
POOL_OWNER_ID = "pay_it_forward"


class IdempotencyConflict(Conflict, ValueError):
    """The idempotency key (or owning operation) was already used for a different request. HTTP 409."""

    def __init__(self, why: str = "idempotency key reused for a different request") -> None:
        Conflict.__init__(self, why)


@dataclass(frozen=True)
class Posting:
    """Outcome of one ledger request. `ok`: the operation stands (new or replayed); False only for an insufficient
    balance (nothing recorded). `replayed`: an identical earlier request already posted it. `transaction_id` and
    `entry_ids` are the actual balanced ledger rows that carry this operation (the original ones on a replay)."""

    ok: bool
    replayed: bool = False
    transaction_id: str | None = None
    entry_ids: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"ok": self.ok, "replayed": self.replayed, "transaction_id": self.transaction_id,
                "entry_ids": list(self.entry_ids)}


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


def _fingerprint(kind: str, currency: str, amount: int, memo: str, lines: list[tuple[str, int]],
                 operation: str | None) -> str:
    canon = json.dumps({"kind": kind, "currency": currency.upper(), "amount": int(amount), "memo": memo[:500],
                        "lines": sorted([acc[:120], int(amt)] for acc, amt in lines), "operation": operation or ""},
                       separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(canon.encode()).hexdigest()


def _request_fp(kind: str, currency: str, amount: int, memo: str, lines: list[Line], operation: str | None) -> str:
    return _fingerprint(kind, currency, amount, memo, [(acc, amt) for acc, _w, amt in lines], operation)


def _stored_fp(db: Session, txn: LedgerTransaction) -> str:
    """Fingerprint recomputed from the entries that were actually posted (proof money moved for that request)."""
    rows = db.execute(select(LedgerEntry.account, LedgerEntry.amount_minor)
                      .where(LedgerEntry.transaction_id == txn.id)).all()
    if not rows or sum(int(a) for _acc, a in rows) != 0:
        return ""  # no (or unbalanced) postings: never counts as an applied request
    fp = _fingerprint(txn.kind, txn.currency, txn.amount_minor, txn.memo, [(acc, int(a)) for acc, a in rows],
                      txn.operation)
    if txn.fingerprint and txn.fingerprint != fp:
        return ""  # stored fingerprint disagrees with the entries: treat as tampered, never replay
    return fp


def _scope(kind: str, wallet_id: str) -> str:
    return f"{kind}:{wallet_id}"[:96]


def _prior(db: Session, scope: str, key: str, kind: str, operation: str | None, fp: str) -> LedgerTransaction | None:
    """The transaction this request replays, or None. Raises IdempotencyConflict on a different request."""
    txn = db.execute(select(LedgerTransaction).where(LedgerTransaction.scope == scope,
                                                     LedgerTransaction.idempotency_key == key)).scalar_one_or_none()
    if txn is None and operation:
        txn = db.execute(select(LedgerTransaction).where(LedgerTransaction.kind == kind,
                                                         LedgerTransaction.operation == operation)).scalar_one_or_none()
    if txn is None:
        return None
    if _stored_fp(db, txn) != fp:
        raise IdempotencyConflict("idempotency key or operation already used for a different request")
    return txn


def _entry_ids(db: Session, txn_id: str) -> list[str]:
    return list(db.execute(select(LedgerEntry.id).where(LedgerEntry.transaction_id == txn_id)
                           .order_by(LedgerEntry.id)).scalars())


def _replay(db: Session, txn: LedgerTransaction) -> Posting:
    return Posting(ok=True, replayed=True, transaction_id=txn.id, entry_ids=_entry_ids(db, txn.id))


def _post(db: Session, scope: str, key: str, kind: str, amount: int, currency: str, memo: str, source: str,
          lines: list[Line], operation: str | None, fp: str) -> Posting:
    """Insert the balanced posting, or replay the identical request a concurrent transaction committed first."""
    if sum(line[2] for line in lines) != 0:
        raise RuntimeError("unbalanced ledger posting refused")
    try:
        with db.begin_nested():
            txn = LedgerTransaction(idempotency_key=key, scope=scope, kind=kind, amount_minor=amount,
                                    currency=currency, memo=memo[:500], source=source[:32], operation=operation,
                                    fingerprint=fp)
            db.add(txn)
            db.flush()
            for account, wallet_id, amt in lines:
                db.add(LedgerEntry(transaction_id=txn.id, account=account[:120], wallet_id=wallet_id,
                                   amount_minor=amt, currency=currency, memo=memo[:500]))
            db.flush()
    except IntegrityError:
        # Another transaction committed the same key/operation first: replay if identical, else 409.
        prior = _prior(db, scope, key, kind, operation, fp)
        if prior is None:
            raise
        return _replay(db, prior)
    return Posting(ok=True, transaction_id=txn.id, entry_ids=_entry_ids(db, txn.id))


def _check_op(operation: str | None) -> str | None:
    if operation is not None and (not isinstance(operation, str) or not 0 < len(operation) <= 120):
        raise BadRequest("operation must be 1..120 chars")
    return operation


def credit_result(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str,
                  source: str = "manual", operation: str | None = None) -> Posting:
    """Record money arriving at the custodian for this wallet. A replay returns the original posting;
    IdempotencyConflict (409) if the key (in this wallet's credit scope) or operation was used for another request."""
    amount = _check_amount(amount_minor)
    key, operation = _check_key(idempotency_key), _check_op(operation)
    w = _lock(db, wallet_id)
    scope = _scope("credit", w.id)
    lines: list[Line] = [(wallet_account(w.id), w.id, amount), (f"external:{source}", None, -amount)]
    fp = _request_fp("credit", w.currency, amount, memo, lines, operation)
    if (prior := _prior(db, scope, key, "credit", operation, fp)) is not None:
        return _replay(db, prior)
    return _post(db, scope, key, "credit", amount, w.currency, memo, source, lines, operation, fp)


def credit(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str, source: str = "manual",
           operation: str | None = None) -> bool:
    """credit_result as a bool: True if posted now, False if this exact request was already applied."""
    return not credit_result(db, wallet_id, amount_minor, memo, idempotency_key, source, operation).replayed


def charge_result(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str,
                  spend_account: str = "spend:general", operation: str | None = None) -> Posting:
    """Record a payment out of the wallet. ok=False (and nothing recorded) if the balance is insufficient.

    The same request again returns the earlier posting (replayed=True, its own transaction and entries) without
    charging again. A different request with the key (or operation) -> IdempotencyConflict.
    """
    amount = _check_amount(amount_minor)
    key, operation = _check_key(idempotency_key), _check_op(operation)
    w = _lock(db, wallet_id)
    scope = _scope("charge", w.id)
    lines: list[Line] = [(wallet_account(w.id), w.id, -amount), (spend_account, None, amount)]
    fp = _request_fp("charge", w.currency, amount, memo, lines, operation)
    if (prior := _prior(db, scope, key, "charge", operation, fp)) is not None:
        return _replay(db, prior)
    if balance(db, w.id) < amount:
        return Posting(ok=False)
    return _post(db, scope, key, "charge", amount, w.currency, memo, "wallet", lines, operation, fp)


def charge(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str,
           spend_account: str = "spend:general", operation: str | None = None) -> bool:
    """charge_result as a bool: True if charged now or already charged by this exact request; False if insufficient."""
    return charge_result(db, wallet_id, amount_minor, memo, idempotency_key, spend_account, operation).ok


def refund_debit(db: Session, wallet_id: str, amount_minor: int, memo: str, idempotency_key: str, source: str,
                 operation: str | None = None) -> bool:
    """Record money the custodian already returned to the payer. Allowed to go negative: it reflects reality.
    True if posted now, False if this exact request was already applied."""
    amount = _check_amount(amount_minor)
    key, operation = _check_key(idempotency_key), _check_op(operation)
    w = _lock(db, wallet_id)
    scope = _scope("refund", w.id)
    lines: list[Line] = [(wallet_account(w.id), w.id, -amount), (f"external:{source}", None, amount)]
    fp = _request_fp("refund", w.currency, amount, memo, lines, operation)
    if _prior(db, scope, key, "refund", operation, fp) is not None:
        return False
    return not _post(db, scope, key, "refund", amount, w.currency, memo, source, lines, operation, fp).replayed


def transfer_result(db: Session, from_wallet_id: str, to_wallet_id: str, amount_minor: int, memo: str,
                    idempotency_key: str, operation: str | None = None) -> Posting:
    """Move recorded funds between two wallets of the same currency. ok=False if insufficient. Keys are scoped to
    the paying wallet; the destination is part of the fingerprint (same key, other destination -> 409)."""
    amount = _check_amount(amount_minor)
    key, operation = _check_key(idempotency_key), _check_op(operation)
    if from_wallet_id == to_wallet_id:
        raise BadRequest("cannot transfer to the same wallet")
    # Lock in a stable order to avoid deadlocks.
    first, second = sorted([from_wallet_id, to_wallet_id])
    wa, wb = _lock(db, first), _lock(db, second)
    src, dst = (wa, wb) if wa.id == from_wallet_id else (wb, wa)
    if src.currency != dst.currency:
        raise BadRequest("currency mismatch")
    scope = _scope("transfer", src.id)
    lines: list[Line] = [(wallet_account(src.id), src.id, -amount), (wallet_account(dst.id), dst.id, amount)]
    fp = _request_fp("transfer", src.currency, amount, memo, lines, operation)
    if (prior := _prior(db, scope, key, "transfer", operation, fp)) is not None:
        return _replay(db, prior)
    if balance(db, src.id) < amount:
        return Posting(ok=False)
    return _post(db, scope, key, "transfer", amount, src.currency, memo, "transfer", lines, operation, fp)


def transfer(db: Session, from_wallet_id: str, to_wallet_id: str, amount_minor: int, memo: str, idempotency_key: str,
             operation: str | None = None) -> bool:
    """transfer_result as a bool (sponsor pools): True if moved now or already moved by this request."""
    return transfer_result(db, from_wallet_id, to_wallet_id, amount_minor, memo, idempotency_key, operation).ok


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
