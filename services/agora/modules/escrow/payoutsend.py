"""Send ONE planned payout row, crash-safe (review finding: money side effects inside the worker's batch).

The payout outbox kind runs isolated (`sideeffects.handler(..., isolated=True)`): its own session, and each
`sideeffects.checkpoint` below is a real commit. For a card row:

1. Under the deal lock: `requested` -> `sending` with `sent_at`, COMMITTED before the partner is called (the deal
   lock is released; no lock is held across the HTTP call).
2. The partner call. A row found in `sending` (an earlier attempt crashed, lost its lease, or its batch rolled back
   after the partner answered) is NEVER re-posted blindly: the partner is first asked for an existing payout/refund
   with this row's server key (`find_by_key`). Found -> recorded as the answer. Not found -> posted again with the
   same idempotency key. A partner without `find_by_key` -> the row stays `sending` and the side effect fails
   (escalated to staff by `payout.reconcile`), because nothing can prove the money did not move.
3. Under the deal lock again: the answer is recorded (`pending`/`paid`/`failed`) and committed.

A `sending` row younger than SEND_LEASE belongs to a worker that may still be waiting for the partner: others raise
`PayoutInFlight` (retried later) instead of touching it. A failed partner call expires the lease at once, so the
retry looks the payout up immediately. Group-wallet rows are internal ledger transfers: posted and committed in one
step (idempotent per key), no partner involved.

Rollback note: an older worker never sets `sending`; rows it left in `requested` are sent as before (same key).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.ids import utcnow

from .models import EscrowDeal, EscrowPayout
from .providers import get_card_provider

SEND_LEASE = timedelta(minutes=5)


class PayoutInFlight(RuntimeError):
    """Another worker is (or may still be) waiting for the partner on this row: retry later."""


class PayoutUnverifiable(RuntimeError):
    """The partner cannot be asked whether an interrupted payout exists: staff must check (never re-posted)."""


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def lease_active(row: EscrowPayout, now: datetime) -> bool:
    return row.status == "sending" and row.sent_at is not None and now - _aware(row.sent_at) < SEND_LEASE


def _post(ctx: dict[str, Any]) -> dict:
    prov = get_card_provider()
    if ctx["op"] == "refund":
        return prov.refund(ctx["hold"], ctx["amount"], ctx["key"], seller_account=ctx["account"])
    # no connected account only happens with the fake partner; the Stripe adapter refuses anything but acct_
    return prov.release(ctx["hold"], ctx["account"] or f"seller:{ctx['seller_id']}", ctx["amount"], ctx["fee"],
                        ctx["key"], currency=ctx["currency"])


def _lookup(ctx: dict[str, Any]) -> dict | None:
    find = getattr(get_card_provider(), "find_by_key", None)
    if find is None:
        raise PayoutUnverifiable(ctx["id"])
    return find(ctx["op"], ctx["key"], hold_ref=ctx["hold"], seller_account=ctx["account"], since=ctx["since"])


def record_answer(row: EscrowPayout, res: dict) -> None:
    from .payout import normalize

    raw = res.get("payout_status") or res.get("status")
    row.provider_ref, row.provider_status, row.checked_at = res.get("ref"), str(raw or "")[:32], utcnow()
    row.status = normalize(row.op, raw) if res.get("ref") else "failed"
    row.last_error = None


def send(db: Session, deal: EscrowDeal, row: EscrowPayout) -> None:
    """Move `row` (requested/sending, the deal locked by the caller) to the partner's answer. Raises when it
    cannot finish now (the side effect retries)."""
    from .payout import lock_deal

    if row.rail == "group_wallet":
        from . import walletrail

        row.provider_ref, row.provider_status, row.status = walletrail.execute(db, deal, row), "posted", "paid"
        sideeffects.checkpoint(db)
        return
    now = utcnow()
    if lease_active(row, now):
        raise PayoutInFlight(row.id)
    recover = row.status == "sending"
    first_sent = row.sent_at if recover and row.sent_at else now
    row.status, row.sent_at = "sending", now
    ctx = {"id": row.id, "op": row.op, "key": row.key, "amount": row.amount_minor, "fee": row.fee_minor,
           "currency": row.currency, "hold": deal.hold_ref or "", "account": deal.seller_account,
           "seller_id": deal.seller_id, "since": _aware(first_sent) - timedelta(days=1)}
    deal_id = deal.id
    sideeffects.checkpoint(db)  # committed: from here a crash leaves `sending`, never a silent `requested`
    try:
        res = _lookup(ctx) if recover else None
        if res is None:
            res = _post(ctx)
    except Exception as exc:
        lock_deal(db, deal_id)
        mine = db.get(EscrowPayout, ctx["id"], populate_existing=True)
        if mine is not None and mine.status == "sending":
            mine.sent_at, mine.last_error = now - SEND_LEASE, type(exc).__name__[:200]  # retry looks it up at once
            sideeffects.checkpoint(db)
        raise
    lock_deal(db, deal_id)
    mine = db.get(EscrowPayout, ctx["id"], populate_existing=True)
    if mine is not None and mine.status == "sending":  # else another worker already recorded the same object
        record_answer(mine, res)
    sideeffects.checkpoint(db)
