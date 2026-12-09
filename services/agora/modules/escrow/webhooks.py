"""Card partner webhooks (signature already checked by the provider's `parse_webhook`).

- Funding (Kimi H11): a `funded` event marks the deal funded only when the partner object matches the deal exactly:
  amount received == deal total, same currency, the deal's own payment intent, connected account and deal metadata.
  Anything else (including a missing amount) puts the deal in `funding_held` for staff review; it is NOT funded.
- Payouts/refunds (Kimi C4): `released`/`release_failed`/`payout_updated`/`refund_updated` events update the
  matching `EscrowPayout` row via `payout.apply_update` (duplicates and stale events are no-ops).
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import sideeffects
from agora.core.errors import Conflict, NotFound

from . import payout
from .models import EscrowDeal, EscrowPayout
from .providers import get_card_provider

PAYOUT_EVENTS = {"released": "paid", "release_failed": "failed", "payout_updated": None, "refund_updated": None,
                 "refunded": None}
REFUND_KIND = "escrow.funding_refund"


def funding_problems(deal: EscrowDeal, evt: dict[str, Any]) -> list[str]:
    out = []
    amount = evt.get("amount_minor")
    if amount is None:
        out.append("the partner event carries no received amount")
    elif int(amount) != int(deal.total_minor):
        out.append(f"received {amount} but the deal total is {deal.total_minor}")
    cur = str(evt.get("currency") or "")
    if not cur:
        out.append("the partner event carries no currency")
    elif cur.upper() != deal.currency.upper():
        out.append(f"currency {cur.upper()} differs from the deal's {deal.currency}")
    if evt.get("deal_id") != deal.id:
        out.append("the payment is not tagged with this deal")
    if deal.seller_account and evt.get("account") != deal.seller_account:
        out.append("the payment landed on another connected account")
    return out


def _funded(db: Session, deal: EscrowDeal, evt: dict[str, Any]) -> dict:
    from .service import mark_funded, record

    if deal.state != "accepted":
        return {"deal_id": deal.id, "state": deal.state}  # duplicate / late event: nothing to do
    problems = funding_problems(deal, evt)
    if problems:
        record(db, deal, None, "funding_held", "funding_held", idem_key=f"funding_held:{deal.hold_ref}",
               problems=problems, amount_minor=evt.get("amount_minor"), currency=evt.get("currency"),
               event_id=evt.get("event_id"), account=evt.get("account"))
        return {"deal_id": deal.id, "state": deal.state, "held": problems}
    meta = dict(deal.meta or {})
    meta["funding"] = {"amount_minor": int(evt["amount_minor"]), "currency": str(evt["currency"]).upper(),
                       "event_id": evt.get("event_id")}
    deal.meta = meta
    mark_funded(db, deal, "card", int(evt["amount_minor"]))
    return {"deal_id": deal.id, "state": deal.state}


def _payout_event(db: Session, evt: dict[str, Any]) -> dict:
    ref = evt.get("object_id")
    row = db.execute(select(EscrowPayout).where(EscrowPayout.provider_ref == ref)).scalars().first() if ref else None
    if row is None:  # e.g. the partner answered before our outbox committed the ref: let the partner retry
        raise NotFound("unknown payout")
    status = PAYOUT_EVENTS.get(evt["type"]) or payout.normalize(row.op, evt.get("status"))
    return payout.apply_update(db, row.id, status, event_id=evt.get("event_id"), amount_minor=evt.get("amount_minor"),
                               currency=evt.get("currency"), provider_status=evt.get("status"))


def card_webhook(db: Session, body: bytes, signature: str) -> dict:
    evt = get_card_provider().parse_webhook(body, signature)
    if evt.get("type") == "account_ready" and evt.get("account"):  # partner finished the seller's KYC
        deals = db.execute(select(EscrowDeal).where(EscrowDeal.seller_account == evt["account"])).scalars().all()
        for d in deals:
            d.kyc_cleared = True
        return {"account": evt["account"], "deals": len(deals)}
    if evt.get("type") in PAYOUT_EVENTS and evt.get("object_id"):
        return _payout_event(db, evt)
    deal = db.execute(select(EscrowDeal).where(EscrowDeal.hold_ref == evt.get("hold_ref"))).scalar_one_or_none()
    if deal is None:
        raise NotFound("unknown hold")
    if evt["type"] == "funded":
        deal = payout.lock_deal(db, deal.id)
        return _funded(db, deal, evt)
    if evt["type"] == "kyc_cleared":
        deal.kyc_cleared = True
    return {"deal_id": deal.id, "state": deal.state}


def review_funding(db: Session, deal_id: str, moderator_id: str, accept: bool, note: str = "") -> dict:
    """Staff decide a held funding after checking it with the partner. Accept -> funded. Reject -> the received
    amount is refunded to the buyer (after commit) and the buyer can fund again (new server key)."""
    from .service import funding_status, get_deal, mark_funded, record

    deal = payout.lock_deal(db, get_deal(db, deal_id).id)
    if deal.state != "funding_held":
        raise Conflict(f"deal is {deal.state}; expected funding_held")
    held = next((e.data for e in _events(db, deal.id, "funding_held")), {})
    if accept:
        record(db, deal, moderator_id, "funding_reviewed", None, accepted=True, note=note[:500])
        mark_funded(db, deal, "card_reviewed", reviewed=True)
        return funding_status(deal)
    meta = dict(deal.meta or {})
    meta["rejected_holds"] = [*(meta.get("rejected_holds") or []), deal.hold_ref]
    meta["fund_attempt"] = int(meta.get("fund_attempt", 1)) + 1
    deal.meta = meta
    amount = held.get("amount_minor")
    if amount:
        # refund on the account the money actually landed on (it may differ from the deal's: that is why it was held)
        sideeffects.enqueue(db, REFUND_KIND, {"deal_id": deal.id, "hold_ref": deal.hold_ref, "amount_minor": int(amount),
                                              "account": held.get("account") or deal.seller_account},
                            key=f"escrow:funding_refund:{deal.hold_ref}")
    hold, deal.hold_ref = deal.hold_ref, None
    record(db, deal, moderator_id, "funding_reviewed", "accepted", accepted=False, note=note[:500], hold_ref=hold,
           refund_minor=amount)
    return funding_status(deal)


def _events(db: Session, deal_id: str, action: str) -> list:
    from .models import EscrowEvent

    return list(db.execute(select(EscrowEvent).where(EscrowEvent.deal_id == deal_id, EscrowEvent.action == action)
                           .order_by(EscrowEvent.created_at.desc())).scalars())


@sideeffects.handler(REFUND_KIND, isolated=True)
def refund_rejected_funding(db: Session, payload: dict[str, Any]) -> None:
    """Isolated (own transaction). The partner is asked for a refund with this key first, so a retry after a
    crash past the partner's idempotency window never refunds twice; a partner without lookup -> plain POST
    with the same idempotency key (the only option it offers)."""
    deal = db.get(EscrowDeal, payload["deal_id"])
    if deal is None:
        return
    prov, key = get_card_provider(), f"funding_reject:{payload['hold_ref']}"
    account = payload.get("account") or deal.seller_account  # rows queued before the fix carry no account
    find = getattr(prov, "find_by_key", None)
    if find is not None and find("refund", key, hold_ref=payload["hold_ref"], seller_account=account) is not None:
        return
    prov.refund(payload["hold_ref"], int(payload["amount_minor"]), key, seller_account=account)
