"""Stripe adapter (cards). Written against the public Stripe REST API; never called by the default tests.

Verified in tests: webhook signature verification (scheme: header `Stripe-Signature: t=<ts>,v1=<hex>`,
HMAC-SHA256 over "<ts>.<raw body>" with the endpoint secret, 5-minute tolerance).
Request shapes (Checkout Sessions, Refunds, Transfers) accepted by stripe-mock (tests/live/test_stripe_mock_live.py);
NOT run against a real Stripe account.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time

import httpx

from .base import CheckoutResult, WebhookError, WebhookEvent

TOLERANCE_SECONDS = 300
_PAID = {"checkout.session.completed", "checkout.session.async_payment_succeeded"}
_EXPIRED = {"checkout.session.expired", "checkout.session.async_payment_failed"}
_REFUNDED = {"charge.refunded"}


def compute_signature(secret: str, timestamp: int, body: bytes) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, body: bytes, header: str, now: float | None = None,
                     tolerance: int = TOLERANCE_SECONDS) -> None:
    if not secret:
        raise WebhookError("webhook secret not configured")
    if not header:
        raise WebhookError("missing Stripe-Signature")
    ts: int | None = None
    sigs: list[str] = []
    for part in header.split(","):
        k, _, v = part.strip().partition("=")
        if k == "t":
            try:
                ts = int(v)
            except ValueError as exc:
                raise WebhookError("bad timestamp") from exc
        elif k == "v1":
            sigs.append(v)
    if ts is None or not sigs:
        raise WebhookError("malformed Stripe-Signature")
    expected = compute_signature(secret, ts, body)
    if not any(hmac.compare_digest(expected, s) for s in sigs):
        raise WebhookError("bad signature")
    if abs((now if now is not None else time.time()) - ts) > tolerance:
        raise WebhookError("stale webhook")


class StripeProvider:
    name = "stripe"

    def __init__(self, secret_key: str, webhook_secret: str, api_base: str = "https://api.stripe.com",
                 client: httpx.Client | None = None) -> None:
        self._key = secret_key
        self.webhook_secret = webhook_secret
        self._base = api_base.rstrip("/")
        self._client = client

    def _post(self, path: str, data: dict[str, str], idempotency_key: str | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self._key}"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        client = self._client or httpx.Client(timeout=20)
        try:
            r = client.post(f"{self._base}{path}", data=data, headers=headers)
            r.raise_for_status()
            return r.json()
        finally:
            if self._client is None:
                client.close()

    def create_checkout(self, *, checkout_id: str, amount_minor: int, currency: str, description: str,
                        success_url: str, cancel_url: str, metadata: dict[str, str]) -> CheckoutResult:
        data = {
            "mode": "payment",
            "client_reference_id": checkout_id,
            "success_url": success_url,
            "cancel_url": cancel_url,
            "line_items[0][quantity]": "1",
            "line_items[0][price_data][currency]": currency.lower(),
            "line_items[0][price_data][unit_amount]": str(amount_minor),
            "line_items[0][price_data][product_data][name]": description,
            "payment_intent_data[metadata][agora_checkout_id]": checkout_id,
        }
        for k, v in metadata.items():
            data[f"metadata[{k}]"] = v
        res = self._post("/v1/checkout/sessions", data, idempotency_key=f"agora-checkout-{checkout_id}")
        return CheckoutResult(provider_ref=res["id"], url=res["url"])

    def parse_webhook(self, body: bytes, headers: dict[str, str]) -> WebhookEvent:
        lower = {k.lower(): v for k, v in headers.items()}
        verify_signature(self.webhook_secret, body, lower.get("stripe-signature", ""))
        try:
            event = json.loads(body)
            obj = event["data"]["object"]
            etype = event["type"]
        except (ValueError, KeyError, TypeError) as exc:
            raise WebhookError("bad body") from exc
        meta = obj.get("metadata") or {}
        checkout_id = obj.get("client_reference_id") or meta.get("agora_checkout_id", "")
        if etype in _PAID:
            if obj.get("payment_status") not in ("paid", "no_payment_required"):
                return WebhookEvent(kind="ignored", raw_type=etype, event_id=event.get("id", ""))
            return WebhookEvent(kind="paid", provider_ref=obj.get("id", ""), checkout_id=checkout_id,
                                amount_minor=obj.get("amount_total"), currency=(obj.get("currency") or "").upper(),
                                event_id=event.get("id", ""), raw_type=etype)
        if etype in _EXPIRED:
            return WebhookEvent(kind="expired", provider_ref=obj.get("id", ""), checkout_id=checkout_id,
                                event_id=event.get("id", ""), raw_type=etype)
        if etype in _REFUNDED:
            # Charge objects carry the PaymentIntent's metadata only if copied; we set it at checkout creation.
            pi_meta = obj.get("metadata") or {}
            return WebhookEvent(kind="refunded", checkout_id=pi_meta.get("agora_checkout_id", ""),
                                amount_minor=obj.get("amount_refunded"), event_id=event.get("id", ""), raw_type=etype)
        return WebhookEvent(kind="ignored", raw_type=etype, event_id=event.get("id", ""))

    def refund(self, *, provider_ref: str, amount_minor: int | None = None) -> str:
        # provider_ref is a PaymentIntent id here (look it up from the session before calling).
        data = {"payment_intent": provider_ref}
        if amount_minor is not None:
            data["amount"] = str(amount_minor)
        return self._post("/v1/refunds", data)["id"]

    def payout(self, *, amount_minor: int, currency: str, destination: str, memo: str, idempotency_key: str) -> str:
        """Stripe Connect transfer to a connected account (e.g. a partner's account). UNVERIFIED design:
        paying a VPS provider's invoice may instead be done by the platform's card; needs a human decision."""
        data = {"amount": str(amount_minor), "currency": currency.lower(), "destination": destination,
                "description": memo[:200]}
        return self._post("/v1/transfers", data, idempotency_key=idempotency_key)["id"]
