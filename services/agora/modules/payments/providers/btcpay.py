"""BTCPay Server adapter (crypto), Greenfield API. Never called by the default (offline) tests.

Webhook verification: header `BTCPay-Sig: sha256=<hex>`, HMAC-SHA256 of the raw body with the webhook secret.
Run against a real BTCPay Server 2.4.7 on regtest (tests/live/test_btcpay_regtest_live.py): invoice creation,
the InvoiceSettled webhook and its signature, invoice refund and store payout endpoints.

Amounts: BTCPay invoices take a decimal string in the invoice currency. We convert from integer minor units
with exact integer arithmetic (no floats). Supported exponents are listed in `CURRENCY_EXPONENT`.
"""
from __future__ import annotations

import hashlib
import hmac
import json

import httpx

from .base import CheckoutResult, WebhookError, WebhookEvent

CURRENCY_EXPONENT = {"USD": 2, "EUR": 2, "GBP": 2, "CHF": 2, "JPY": 0, "BTC": 8, "SATS": 0}


def minor_to_decimal(amount_minor: int, currency: str) -> str:
    exp = CURRENCY_EXPONENT.get(currency.upper(), 2)
    if exp == 0:
        return str(amount_minor)
    sign = "-" if amount_minor < 0 else ""
    whole, frac = divmod(abs(amount_minor), 10**exp)
    return f"{sign}{whole}.{frac:0{exp}d}"


def decimal_to_minor(value: str, currency: str) -> int:
    exp = CURRENCY_EXPONENT.get(currency.upper(), 2)
    s = str(value).strip()
    neg = s.startswith("-")
    s = s.lstrip("+-")
    whole, _, frac = s.partition(".")
    if not (whole or frac) or not (whole or "0").isdigit() or (frac and not frac.isdigit()):
        raise ValueError("bad decimal")
    if len(frac) > exp and frac[exp:].strip("0"):
        raise ValueError("more precision than the currency allows")
    frac = (frac + "0" * exp)[:exp]
    n = int(whole or "0") * 10**exp + (int(frac) if frac else 0)
    return -n if neg else n


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class BTCPayProvider:
    name = "btcpay"

    def __init__(self, base_url: str, api_key: str, store_id: str, webhook_secret: str,
                 client: httpx.Client | None = None) -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key
        self.store_id = store_id
        self.webhook_secret = webhook_secret
        self._client = client

    def _post(self, path: str, payload: dict) -> dict:
        client = self._client or httpx.Client(timeout=20)
        try:
            r = client.post(f"{self._base}{path}", json=payload, headers={"Authorization": f"token {self._key}"})
            r.raise_for_status()
            return r.json()
        finally:
            if self._client is None:
                client.close()

    def create_checkout(self, *, checkout_id: str, amount_minor: int, currency: str, description: str,
                        success_url: str, cancel_url: str, metadata: dict[str, str]) -> CheckoutResult:
        payload = {
            "amount": minor_to_decimal(amount_minor, currency),
            "currency": currency.upper(),
            "metadata": {"orderId": checkout_id, "itemDesc": description, **metadata},
            "checkout": {"redirectURL": success_url},
        }
        res = self._post(f"/api/v1/stores/{self.store_id}/invoices", payload)
        return CheckoutResult(provider_ref=res["id"], url=res["checkoutLink"])

    def parse_webhook(self, body: bytes, headers: dict[str, str]) -> WebhookEvent:
        if not self.webhook_secret:
            raise WebhookError("webhook secret not configured")
        got = {k.lower(): v for k, v in headers.items()}.get("btcpay-sig", "")
        if not got or not hmac.compare_digest(got, sign(self.webhook_secret, body)):
            raise WebhookError("bad signature")
        try:
            data = json.loads(body)
            etype = data["type"]
        except (ValueError, KeyError, TypeError) as exc:
            raise WebhookError("bad body") from exc
        if data.get("storeId") and data["storeId"] != self.store_id:
            raise WebhookError("wrong store")
        meta = data.get("metadata") or {}
        ref = data.get("invoiceId", "")
        checkout_id = meta.get("agora_checkout_id") or meta.get("orderId", "")
        eid = data.get("deliveryId", "")
        if etype == "InvoiceSettled":
            # Amount is taken from our stored checkout (the settled webhook does not carry it reliably).
            return WebhookEvent(kind="paid", provider_ref=ref, checkout_id=checkout_id, event_id=eid, raw_type=etype)
        if etype in ("InvoiceExpired", "InvoiceInvalid"):
            return WebhookEvent(kind="expired", provider_ref=ref, checkout_id=checkout_id, event_id=eid, raw_type=etype)
        return WebhookEvent(kind="ignored", provider_ref=ref, event_id=eid, raw_type=etype)

    def refund(self, *, provider_ref: str, amount_minor: int | None = None) -> str:
        payload: dict = {"refundVariant": "CurrentRate"}
        res = self._post(f"/api/v1/stores/{self.store_id}/invoices/{provider_ref}/refund", payload)
        return res.get("id", "")

    def payout(self, *, amount_minor: int, currency: str, destination: str, memo: str, idempotency_key: str) -> str:
        payload = {"destination": destination, "amount": minor_to_decimal(amount_minor, currency),
                   "payoutMethodId": "BTC-CHAIN", "metadata": {"memo": memo[:200], "idempotencyKey": idempotency_key}}
        return self._post(f"/api/v1/stores/{self.store_id}/payouts", payload).get("id", "")
