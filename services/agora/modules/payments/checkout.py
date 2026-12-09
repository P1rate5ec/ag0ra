"""Hosted checkouts (wallet top-ups) and provider webhooks.

Flow: create Checkout row -> provider hosted page (web only) -> provider webhook "paid" -> credit the wallet
with idempotency key "checkout:<id>" (operation "checkout:<id>") -> mark any linked contribution paid.

Webhooks are stored in a durable inbox first (inbox.py, audit C5) and applied here by `apply_event`, which is
idempotent: duplicate, late and out-of-order events never post value twice. An event whose checkout is not
visible yet (its creating transaction has not committed) stays pending and is retried; the checkout's own commit
triggers a reconcile (side effect "payments.reconcile_checkout"), and the inbox worker retries the rest.
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events, sideeffects
from agora.core.config import get_settings
from agora.core.errors import BadRequest

from . import ledger
from .models import Checkout, WebhookInbox
from .providers import get_provider, payments_settings, provider_for_method

log = logging.getLogger("agora.payments")
MAX_TOPUP_MINOR = 1_000_000  # 10,000.00 in a 2-decimal currency: larger amounts need partner KYC flows


def create_checkout(db: Session, wallet_id: str, payer_user_id: str, amount_minor: int, method: str = "card",
                    contribution_id: str | None = None) -> dict:
    from .killswitch import require_payments_open

    require_payments_open(db)
    ledger._check_amount(amount_minor)
    if amount_minor > MAX_TOPUP_MINOR:
        raise BadRequest("amount above the per-checkout limit")
    if method not in ("card", "crypto"):
        raise BadRequest("method must be card or crypto")
    w = ledger.get_wallet(db, wallet_id)
    provider_name = provider_for_method(method)
    provider = get_provider(provider_name)
    c = Checkout(wallet_id=w.id, payer_user_id=payer_user_id, amount_minor=amount_minor, currency=w.currency,
                 method=method, provider=provider_name, contribution_id=contribution_id)
    db.add(c)
    db.flush()
    base = get_settings().public_base_url.rstrip("/")
    s = payments_settings()
    res = provider.create_checkout(
        checkout_id=c.id, amount_minor=amount_minor, currency=w.currency, description="Agora wallet top-up",
        success_url=base + s.success_path, cancel_url=base + s.cancel_path,
        metadata={"agora_checkout_id": c.id, "agora_wallet_id": w.id},
    )
    c.provider_ref, c.url = res.provider_ref, res.url
    db.flush()
    # A webhook that raced this (still uncommitted) transaction is waiting in the inbox: apply it after commit.
    sideeffects.enqueue(db, "payments.reconcile_checkout", {"checkout_id": c.id}, key=f"payments:reconcile:{c.id}")
    return checkout_dict(c)


def checkout_dict(c: Checkout) -> dict:
    return {"checkout_id": c.id, "wallet_id": c.wallet_id, "amount_minor": c.amount_minor, "currency": c.currency,
            "method": c.method, "provider": c.provider, "url": c.url, "status": c.status,
            "contribution_id": c.contribution_id}


def _find(db: Session, ev: WebhookInbox) -> Checkout | None:
    """The event's checkout, row-locked (Postgres) so concurrent events for one checkout apply one at a time."""
    if ev.checkout_id:
        c = db.execute(select(Checkout).where(Checkout.id == ev.checkout_id).with_for_update()).scalar_one_or_none()
        if c is not None and c.provider == ev.provider:
            return c
    if ev.provider_ref:
        return db.execute(select(Checkout).where(Checkout.provider == ev.provider, Checkout.provider_ref == ev.provider_ref)
                          .with_for_update()).scalar_one_or_none()
    return None


def apply_event(db: Session, ev: WebhookInbox) -> str | None:
    """Apply one stored webhook. Returns the outcome, or None when it cannot be applied YET (retry later):
    unknown checkout (possibly still being committed), or a refund that arrived before its payment."""
    c = _find(db, ev)
    if c is None:
        ev.last_error = "unknown_checkout"
        log.warning("payments webhook for unknown checkout (provider=%s, inbox=%s); will retry", ev.provider, ev.id)
        return None
    if ev.kind == "paid":
        return _mark_paid(db, c, ev)
    if ev.kind == "expired":
        if c.status == "pending":
            c.status = "expired"  # a later "paid" still credits: money that arrived is recorded
    elif ev.kind == "refunded":
        if c.status in ("pending", "expired"):
            ev.last_error = "refund_before_payment"
            return None  # out of order: wait for the payment event (dead-lettered for staff if it never comes)
        if c.status == "paid":
            if ev.currency and ev.currency.upper() != c.currency.upper():
                return "currency_mismatch"  # held for staff review: never debit in another currency
            # Stripe's charge.refunded carries amount_refunded: the CUMULATIVE refunded amount. Debit only what is
            # new since the last applied refund; duplicates and out-of-order smaller totals debit nothing.
            cumulative = int(ev.amount_minor) if ev.amount_minor else c.amount_minor
            if cumulative > c.amount_minor:
                return "amount_mismatch"  # more refunded than the top-up: held for staff review
            delta = cumulative - int(c.refunded_minor or 0)
            if delta > 0:
                ledger.refund_debit(db, c.wallet_id, delta, "refund of top-up", f"refund:{c.id}:{cumulative}",
                                    source=c.provider, operation=f"refund:{c.id}:{cumulative}")
                c.refunded_minor = cumulative
            if int(c.refunded_minor or 0) >= c.amount_minor:
                c.status = "refunded"
    db.flush()
    return c.status


def _mark_paid(db: Session, c: Checkout, ev: WebhookInbox) -> str:
    # Trust only our stored amount (SEC-001). A provider-reported amount that differs (underpayment, overpayment) or
    # another currency is not credited: the inbox holds the event for staff review (status "held").
    amount = c.amount_minor
    if ev.amount_minor is not None and int(ev.amount_minor) != c.amount_minor:
        log.warning("payments webhook amount differs from checkout %s; not credited", c.id)
        return "amount_mismatch"
    if ev.currency and ev.currency.upper() != c.currency.upper():
        log.warning("payments webhook currency mismatch for checkout %s; not credited", c.id)
        return "currency_mismatch"
    if c.status == "refunded":
        return "refunded"  # a late/duplicate "paid" after the refund: already credited and debited once
    if amount > 0:
        ledger.credit(db, c.wallet_id, amount, "wallet top-up", f"checkout:{c.id}", source=c.provider,
                      operation=f"checkout:{c.id}")
    first_time = c.status != "paid"
    c.status = "paid"
    db.flush()
    if first_time:
        if c.contribution_id:
            from .splits import mark_contribution_paid

            mark_contribution_paid(db, c.contribution_id, paid_by=c.payer_user_id)
        events.publish(db, "payments.topup_paid", {"wallet_id": c.wallet_id, "checkout_id": c.id,
                                                   "amount_minor": amount, "payer_user_id": c.payer_user_id})
        from .service import check_wallet

        check_wallet(db, c.wallet_id)
    return "paid"
