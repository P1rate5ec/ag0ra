"""Hosted checkouts (wallet top-ups) and provider webhooks.

Flow: create Checkout row -> provider hosted page (web only) -> provider webhook "paid" -> credit the wallet
with idempotency key "checkout:<id>" -> mark any linked contribution paid. Replayed webhooks are harmless.
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from agora.core import events
from agora.core.config import get_settings
from agora.core.errors import BadRequest, NotFound

from . import ledger
from .models import Checkout
from .providers import WebhookEvent, get_provider, payments_settings, provider_for_method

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
    return checkout_dict(c)


def checkout_dict(c: Checkout) -> dict:
    return {"checkout_id": c.id, "wallet_id": c.wallet_id, "amount_minor": c.amount_minor, "currency": c.currency,
            "method": c.method, "provider": c.provider, "url": c.url, "status": c.status,
            "contribution_id": c.contribution_id}


def _find(db: Session, provider: str, ev: WebhookEvent) -> Checkout | None:
    if ev.checkout_id:
        c = db.get(Checkout, ev.checkout_id)
        if c is not None and c.provider == provider:
            return c
    if ev.provider_ref:
        return db.execute(select(Checkout).where(Checkout.provider == provider, Checkout.provider_ref == ev.provider_ref)
                          ).scalar_one_or_none()
    return None


def handle_webhook(db: Session, provider_name: str, body: bytes, headers: dict[str, str]) -> dict:
    """Verify + apply a provider webhook. Raises WebhookError on a bad signature (route returns 400)."""
    try:
        provider = get_provider(provider_name)
    except LookupError as exc:
        raise NotFound("provider not configured") from exc
    ev = provider.parse_webhook(body, headers)
    if ev.kind not in ("paid", "expired", "refunded"):
        return {"status": "ignored"}
    c = _find(db, provider_name, ev)
    if c is None:
        log.warning("payments webhook for unknown checkout (provider=%s)", provider_name)
        return {"status": "unknown_checkout"}
    if ev.kind == "paid":
        return _mark_paid(db, c, ev)
    if ev.kind == "expired" and c.status == "pending":
        c.status = "expired"
    if ev.kind == "refunded" and c.status == "paid":
        amt = int(ev.amount_minor) if ev.amount_minor else c.amount_minor
        ledger.refund_debit(db, c.wallet_id, amt, "refund of top-up", f"refund:{c.id}", source=c.provider)
        c.status = "refunded"
    db.flush()
    return {"status": c.status}


def _mark_paid(db: Session, c: Checkout, ev: WebhookEvent) -> dict:
    # Trust only our stored amount (SEC-001): a provider-reported amount that differs is logged and not credited.
    amount = c.amount_minor
    if ev.amount_minor is not None and int(ev.amount_minor) != c.amount_minor:
        log.warning("payments webhook amount differs from checkout %s; not credited", c.id)
        return {"status": "amount_mismatch"}
    if ev.currency and ev.currency.upper() != c.currency.upper():
        log.warning("payments webhook currency mismatch for checkout %s; not credited", c.id)
        return {"status": "currency_mismatch"}
    if amount > 0:
        ledger.credit(db, c.wallet_id, amount, "wallet top-up", f"checkout:{c.id}", source=c.provider)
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
    return {"status": "paid"}
