"""Milestone payouts and refunds: claimed once, sent after commit, final only when confirmed (audits C2, Kimi C3/C4).

1. The caller locks the deal row (`lock_deal`) and claims the milestone with a conditional UPDATE
   (`state -> 'releasing' WHERE state IN from_states`). Only one of two concurrent requests wins the claim.
2. The claim writes one `EscrowPayout` row per money movement (deterministic server-only key such as
   `release:{milestone_id}`; client Idempotency-Keys never reach a provider) and enqueues a side effect.
3. After commit the handler executes each row on the deal's own rail:
   - card: the partner payout/refund. The partner's answer is NOT settlement: a payout is `pending` until the
     partner confirms it (`payout.paid` webhook or a status poll); a failure moves the milestone to
     `payout_failed` (retryable). A paid payout that later fails is `reversed` and reopens the milestone.
   - group_wallet: balanced transfers on the internal ledger out of the deal's escrow wallet (`walletrail`);
     never the card partner. Paid at once.
4. The milestone becomes released/refunded/split only when every row is `paid`. `reconcile` (escrow tick)
   re-drives rows stuck in `requested` and polls rows `pending` at the partner.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.errors import Conflict, Forbidden, NotFound
from agora.core.ids import utcnow

from .models import EscrowDeal, EscrowMilestone, EscrowPayout
from .providers import get_card_provider

log = logging.getLogger("agora.escrow")
KIND = "escrow.card_payout"
POLL_KIND = "escrow.payout_poll"
STUCK_AFTER = timedelta(minutes=10)
POLL_AFTER = timedelta(hours=1)
LIVE = ("requested", "sending", "pending", "paid", "failed", "reversed")  # "retried" rows were replaced by a new attempt


class PaymentsPaused(RuntimeError):
    """The "payments" kill switch is on: the outbox retries the payout later."""


def rail_of(deal: EscrowDeal) -> str:
    """group_wallet (internal ledger) | card (payment partner) | crypto (2-of-3 PSBT)."""
    if deal.provider == "group_wallet":
        return "group_wallet"
    return "card" if deal.rail == "card" else "crypto"


def is_card(deal: EscrowDeal) -> bool:
    """Settled by a claimed payout (card partner or the internal group-wallet ledger), not by a PSBT."""
    return rail_of(deal) in ("card", "group_wallet")


def normalize(op_kind: str, status: str | None) -> str:
    """Map a provider status to requested/pending/paid/failed. Unknown -> pending (never assume money moved)."""
    s = (status or "").lower()
    if s in ("paid", "succeeded", "refunded"):
        return "paid"
    if s in ("failed", "canceled", "cancelled"):
        return "failed"
    return "pending"


def _locking(db: Session, q: Any) -> Any:
    q = q.execution_options(populate_existing=True)
    return q.with_for_update() if db.get_bind().dialect.name == "postgresql" else q


def lock_deal(db: Session, deal_id: str | None = None, dispute_id: str | None = None) -> EscrowDeal:
    """Row-lock the deal (FOR UPDATE on Postgres) and reload it and its milestones from the database."""
    db.flush()
    q = select(EscrowDeal).where(EscrowDeal.id == deal_id if deal_id else EscrowDeal.dispute_id == dispute_id)
    deal = db.execute(_locking(db, q)).scalar_one_or_none()
    if deal is None:
        raise NotFound("deal not found" if deal_id else "no deal for this dispute")
    db.execute(select(EscrowMilestone).where(EscrowMilestone.deal_id == deal.id)
               .execution_options(populate_existing=True)).scalars().all()
    return deal


def op(kind: str, key: str, amount: int, ref_name: str, fee: int = 0) -> dict[str, Any]:
    return {"op": kind, "key": key, "amount": int(amount), "fee": int(fee), "ref_name": ref_name}


def _destination(deal: EscrowDeal, kind: str) -> str:
    if rail_of(deal) == "group_wallet":
        return f"group:{deal.buyer_group_id}" if kind == "refund" else f"user:{deal.seller_id}"
    return deal.seller_account or ""


def claim(db: Session, deal: EscrowDeal, ms: EscrowMilestone, from_states: tuple[str, ...], *, amounts: dict,
          outcome: str | None, final_state: str, ops: list[dict], event: str, actor: str | None,
          event_data: dict | None = None) -> bool:
    """Move the milestone to 'releasing' iff it is still in `from_states`; plan its payouts. False: lost the race."""
    plan: dict[str, Any] = {**amounts, "pending": True, "status": "requested", "attempt": 1,
                            "final_state": final_state, "event": {"action": event, "data": dict(event_data or {})}}
    if outcome:
        plan["outcome"] = outcome
    db.flush()
    res = db.execute(update(EscrowMilestone)
                     .where(EscrowMilestone.id == ms.id, EscrowMilestone.state.in_(from_states))
                     .values(state="releasing", payout=plan, updated_at=utcnow())
                     .execution_options(synchronize_session=False))
    db.refresh(ms)
    if res.rowcount != 1:
        return False
    for o in ops:
        db.add(EscrowPayout(deal_id=deal.id, milestone_id=ms.id, rail=rail_of(deal), op=o["op"],
                            key=f"{o['key']}"[:160], amount_minor=o["amount"], fee_minor=o["fee"],
                            currency=deal.currency, destination=_destination(deal, o["op"]), ref_name=o["ref_name"]))
    db.flush()
    sideeffects.enqueue(db, KIND, {"milestone_id": ms.id, "actor": actor}, key=f"escrow:payout:{ms.id}")
    return True


def pending(ms: EscrowMilestone) -> bool:
    return ms.state == "releasing" and bool((ms.payout or {}).get("pending"))


def rows_of(db: Session, milestone_id: str) -> list[EscrowPayout]:
    return list(db.execute(select(EscrowPayout).where(EscrowPayout.milestone_id == milestone_id)
                           .order_by(EscrowPayout.created_at, EscrowPayout.key)
                           .execution_options(populate_existing=True)).scalars())


@sideeffects.handler(KIND, isolated=True)
def run_payout(db: Session, payload: dict[str, Any]) -> None:
    """Outbox handler (after commit; retried; isolated: each row's progress is committed, see payoutsend.py).
    Idempotent: a sent row is never sent again, an interrupted one is looked up at the partner first."""
    from . import payoutsend
    from .killswitch import payments_paused

    if payments_paused(db):
        raise PaymentsPaused("payments kill switch is on")
    first = db.get(EscrowMilestone, payload["milestone_id"])
    if first is None:
        return
    deal_id, ms_id = first.deal_id, first.id
    while True:
        deal = lock_deal(db, deal_id)
        ms = db.get(EscrowMilestone, ms_id)
        if ms is None or not pending(ms):
            return
        row = next((p for p in rows_of(db, ms.id) if p.status in ("requested", "sending")), None)
        if row is None:
            settle(db, deal, ms, payload.get("actor"))
            return
        payoutsend.send(db, deal, row)


def settle(db: Session, deal: EscrowDeal, ms: EscrowMilestone, actor: str | None) -> None:
    """Move the milestone on from what its payout rows say: all paid -> final state; any failed -> payout_failed."""
    from .service import _notify, record
    from .settlement import _maybe_finish

    rows = [r for r in rows_of(db, ms.id) if r.status in LIVE]
    plan = dict(ms.payout or {})
    attempt = int(plan.get("attempt", 1))
    bad = [r for r in rows if r.status in ("failed", "reversed")]
    if bad:
        if ms.state != "payout_failed":
            ms.payout, ms.state = {**plan, "pending": False, "status": "failed"}, "payout_failed"
            record(db, deal, actor, "payout_failed", None, idem_key=f"payout_failed:{ms.id}:{attempt}",
                   milestone_id=ms.id, keys=[r.key for r in bad])
            for uid in (deal.buyer_id, deal.seller_id):
                _notify(db, uid, "escrow_payout_failed", "A payout did not go through", deal)
        return
    if not rows or any(r.status != "paid" for r in rows):
        if ms.state == "releasing" and plan.get("status") != "pending" and any(r.status == "pending" for r in rows):
            ms.payout = {**plan, "status": "pending"}  # the partner accepted it; waiting for its confirmation
        return
    if ms.state != "releasing":
        return
    refs = {r.ref_name: r.provider_ref for r in rows}
    ev = plan.get("event") or {}
    ms.payout = {**plan, **refs, "pending": False, "status": "paid"}
    ms.state = plan.get("final_state", "released")
    record(db, deal, actor, ev.get("action", "milestone_released"), None,
           idem_key=f"payout:{ms.id}" if attempt == 1 else f"payout:{ms.id}:{attempt}",
           milestone_id=ms.id, **(ev.get("data") or {}))
    _maybe_finish(db, deal, actor)


def apply_update(db: Session, row_id: str, status: str, *, event_id: str | None = None,
                 amount_minor: int | None = None, currency: str | None = None,
                 provider_status: str | None = None) -> dict[str, Any]:
    """A partner's word on one payout/refund (webhook or poll). Duplicate and stale events change nothing:
    failed/reversed/retried are terminal for a row; paid -> failed means the bank returned it (reversed)."""
    from .service import record

    first = db.get(EscrowPayout, row_id)
    if first is None:
        raise NotFound("unknown payout")
    deal = lock_deal(db, first.deal_id)
    row = db.execute(_locking(db, select(EscrowPayout).where(EscrowPayout.id == row_id))).scalar_one()
    out = {"payout_id": row.id, "deal_id": deal.id, "status": row.status}
    if event_id and event_id == row.last_event_id:
        return {**out, "duplicate": True}
    if (amount_minor is not None and int(amount_minor) != row.amount_minor) or \
            (currency and currency.upper() != row.currency.upper()):
        row.last_error = "partner amount/currency differs from the planned payout"
        record(db, deal, None, "payout_mismatch", None, payout_id=row.id, amount_minor=amount_minor,
               currency=currency)
        return {**out, "held": True}
    row.last_event_id, row.checked_at = event_id or row.last_event_id, utcnow()
    if provider_status:
        row.provider_status = provider_status[:32]
    new = row.status
    if row.status in ("requested", "pending") and status in ("pending", "paid", "failed"):
        new = status
    elif row.status == "paid" and status == "failed":
        new = "reversed"
    if new == row.status:
        return out
    row.status = new
    db.flush()
    ms = db.get(EscrowMilestone, row.milestone_id)
    if ms is None:
        return {**out, "status": new}
    if new == "reversed" and ms.state != "releasing":
        _reopen(db, deal, ms, row)
    else:
        settle(db, deal, ms, None)
    return {**out, "status": new, "milestone_state": ms.state}


def _reopen(db: Session, deal: EscrowDeal, ms: EscrowMilestone, row: EscrowPayout) -> None:
    """A confirmed payout came back: the milestone is not settled any more; the deal waits for a retry."""
    from .service import _notify, record

    attempt = int((ms.payout or {}).get("attempt", 1))
    ms.payout, ms.state = {**(ms.payout or {}), "pending": False, "status": "reversed"}, "payout_failed"
    to = "settling" if deal.state in ("released", "closed") else None
    record(db, deal, None, "payout_reversed", to, idem_key=f"payout_reversed:{row.id}", milestone_id=ms.id,
           attempt=attempt)
    for uid in (deal.buyer_id, deal.seller_id):
        _notify(db, uid, "escrow_payout_failed", "A payout was returned by the bank", deal)


def retry(db: Session, deal_id: str, milestone_id: str, user_id: str, is_moderator: bool = False) -> EscrowMilestone:
    """Send the failed/returned movements of a `payout_failed` milestone again with new server keys. Money can
    only go where it was planned (seller's account / buyer), so either party or a moderator may retry."""
    from .killswitch import require_payments_open
    from .service import get_milestone, record, role_of

    require_payments_open(db)
    deal = lock_deal(db, deal_id)
    if not is_moderator and role_of(db, deal, user_id) is None:
        raise NotFound("deal not found")
    ms = get_milestone(db, deal, milestone_id)
    if ms.state != "payout_failed":
        if ms.state == "releasing":
            if is_moderator and (ms.payout or {}).get("escalated"):
                _resume(db, deal, ms, user_id)
            return ms
        raise Conflict(f"milestone is {ms.state}; only a failed payout can be retried")
    if not is_moderator and role_of(db, deal, user_id) not in ("buyer", "seller"):
        raise Forbidden("only the parties or a moderator can retry a payout")
    attempt = int((ms.payout or {}).get("attempt", 1)) + 1
    for r in rows_of(db, ms.id):
        if r.status in ("failed", "reversed"):
            r.status = "retried"
            base = r.key.split(":retry", 1)[0]
            db.add(EscrowPayout(deal_id=deal.id, milestone_id=ms.id, rail=r.rail, op=r.op, key=f"{base}:retry{attempt}",
                                attempt=attempt, amount_minor=r.amount_minor, fee_minor=r.fee_minor,
                                currency=r.currency, destination=r.destination, ref_name=r.ref_name))
    ms.payout = {**(ms.payout or {}), "pending": True, "status": "requested", "attempt": attempt}
    ms.state = "releasing"
    db.flush()
    record(db, deal, user_id, "payout_retry", None, idem_key=f"payout_retry:{ms.id}:{attempt}", milestone_id=ms.id)
    sideeffects.enqueue(db, KIND, {"milestone_id": ms.id, "actor": user_id}, key=f"escrow:payout:{ms.id}")
    return ms


def _resume(db: Session, deal: EscrowDeal, ms: EscrowMilestone, user_id: str) -> None:
    """Staff resume an escalated payout (after fixing its cause): the same rows, the same keys, a fresh budget."""
    from .service import record

    plan = {k: v for k, v in (ms.payout or {}).items() if k not in ("escalated", "escalated_at")}
    ms.payout = {**plan, "redrives": 0}
    n = int(plan.get("resumed", 0)) + 1
    ms.payout = {**ms.payout, "resumed": n}
    db.flush()
    record(db, deal, user_id, "payout_resumed", None, idem_key=f"payout_resumed:{ms.id}:{n}", milestone_id=ms.id)
    sideeffects.enqueue(db, KIND, {"milestone_id": ms.id, "actor": user_id}, key=f"escrow:payout:{ms.id}")


@sideeffects.handler(POLL_KIND)
def poll_payout(db: Session, payload: dict[str, Any]) -> None:
    """Ask the partner for a pending payout's/refund's current status (independent of webhook delivery)."""
    row = db.get(EscrowPayout, payload["payout_id"])
    if row is None or row.status not in ("pending", "paid") or not row.provider_ref:
        return
    deal = db.get(EscrowDeal, row.deal_id)
    prov = get_card_provider()
    fetch = getattr(prov, "payout_status" if row.op == "release" else "refund_status", None)
    if deal is None or fetch is None:
        return
    res = fetch(row.provider_ref, deal.seller_account)
    apply_update(db, row.id, normalize(row.op, res.get("status")), amount_minor=res.get("amount_minor"),
                 currency=res.get("currency"), provider_status=res.get("status"))


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


MAX_REDRIVES = 3  # dead -> re-driven cycles before a stuck payout is escalated to staff instead


def _escalate(db: Session, ms: EscrowMilestone, plan: dict[str, Any], now: datetime) -> None:
    """Stop re-driving a payout whose outbox keeps dying (e.g. a ledger that can never fund it): staff look at it
    (`money_inventory`, the deal's audit trail) and resume it with retry-payout once the cause is fixed."""
    from .service import _notify, record

    deal = db.get(EscrowDeal, ms.deal_id)
    ms.payout = {**plan, "escalated": True, "escalated_at": now.isoformat()}
    if deal is None:
        return
    record(db, deal, None, "payout_escalated", None, idem_key=f"payout_escalated:{ms.id}:{plan.get('attempt', 1)}",
           milestone_id=ms.id, redrives=int(plan.get("redrives", 0)))
    log.error("escrow payout escalated to staff: deal=%s milestone=%s after %s re-drives", deal.id, ms.id,
              plan.get("redrives", 0))
    for uid in (deal.buyer_id, deal.seller_id):
        if uid:
            _notify(db, uid, "escrow_payout_failed", "A payout needs a staff check; nothing was lost", deal)


def _stuck(row: EscrowPayout, ms: EscrowMilestone, now: datetime) -> bool:
    from .payoutsend import lease_active

    return pending(ms) and now - _aware(ms.updated_at) >= STUCK_AFTER and not lease_active(row, now) \
        and not (ms.payout or {}).get("escalated")


def reconcile(db: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    """Re-drive rows stuck in 'requested'/'sending' (their outbox row died) and poll rows still 'pending' at the
    partner. A milestone re-driven MAX_REDRIVES times whose outbox died again is escalated to staff instead of
    looping dead -> re-drive -> dead forever."""
    now = now or utcnow()
    out: list[dict[str, Any]] = []
    rows = db.execute(select(EscrowPayout, EscrowMilestone).join(EscrowMilestone,
                                                                 EscrowMilestone.id == EscrowPayout.milestone_id)
                      .where(EscrowPayout.status.in_(("requested", "sending", "pending")))).all()
    seen: set[str] = set()
    for row, ms in rows:
        if row.status in ("requested", "sending"):
            if ms.id in seen or not _stuck(row, ms, now):
                continue
            seen.add(ms.id)
            key = f"escrow:payout:{ms.id}"
            if db.scalar(select(sideeffects.SideEffect.id).where(sideeffects.SideEffect.key == key,
                                                                 sideeffects.SideEffect.status == "pending")):
                continue  # still being retried by the outbox
            plan = dict(ms.payout or {})
            if int(plan.get("redrives", 0)) >= MAX_REDRIVES:
                _escalate(db, ms, plan, now)
                out.append({"deal_id": row.deal_id, "milestone_id": ms.id, "action": "payout_escalated"})
                continue
            ms.payout = {**plan, "redrives": int(plan.get("redrives", 0)) + 1}
            sideeffects.enqueue(db, KIND, {"milestone_id": ms.id, "actor": None}, key=key)
            out.append({"deal_id": row.deal_id, "milestone_id": ms.id, "action": "payout_retry"})
        elif now - _aware(row.checked_at or row.updated_at) >= POLL_AFTER and \
                sideeffects.enqueue(db, POLL_KIND, {"payout_id": row.id}, key=f"escrow:poll:{row.id}"):
            out.append({"deal_id": row.deal_id, "milestone_id": ms.id, "action": "payout_poll"})
    return out
