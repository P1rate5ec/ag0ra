"""In-memory provider for tests and local dev. Webhooks are HMAC-SHA256 signed with a test secret."""
from __future__ import annotations

import hashlib
import hmac
import json

from .base import CheckoutResult, WebhookError, WebhookEvent


class FakeProvider:
    name = "fake"

    def __init__(self, webhook_secret: str = "fake-webhook-secret") -> None:
        self.webhook_secret = webhook_secret
        self.checkouts: dict[str, dict] = {}
        self.refunds: list[dict] = []
        self.payouts: list[dict] = []

    def create_checkout(self, *, checkout_id: str, amount_minor: int, currency: str, description: str,
                        success_url: str, cancel_url: str, metadata: dict[str, str]) -> CheckoutResult:
        ref = f"fake_cs_{checkout_id}"
        self.checkouts[ref] = {"checkout_id": checkout_id, "amount_minor": amount_minor, "currency": currency,
                               "metadata": dict(metadata)}
        return CheckoutResult(provider_ref=ref, url=f"https://fake-pay.invalid/checkout/{ref}")

    def sign(self, body: bytes) -> str:
        return hmac.new(self.webhook_secret.encode(), body, hashlib.sha256).hexdigest()

    def make_webhook(self, ref: str, kind: str = "paid", event_id: str | None = None) -> tuple[bytes, dict[str, str]]:
        """Build a signed webhook body as the fake provider would send it (tests)."""
        c = self.checkouts[ref]
        body = json.dumps({"id": event_id or f"evt_{kind}_{ref}", "kind": kind, "ref": ref,
                           "checkout_id": c["checkout_id"], "amount_minor": c["amount_minor"],
                           "currency": c["currency"]}).encode()
        return body, {"x-fake-signature": self.sign(body)}

    def parse_webhook(self, body: bytes, headers: dict[str, str]) -> WebhookEvent:
        sig = {k.lower(): v for k, v in headers.items()}.get("x-fake-signature", "")
        if not sig or not hmac.compare_digest(sig, self.sign(body)):
            raise WebhookError("bad signature")
        try:
            data = json.loads(body)
        except ValueError as exc:
            raise WebhookError("bad body") from exc
        return WebhookEvent(kind=data.get("kind", "ignored"), provider_ref=data.get("ref", ""),
                            checkout_id=data.get("checkout_id", ""), amount_minor=data.get("amount_minor"),
                            currency=data.get("currency", ""), event_id=data.get("id", ""), raw_type=data.get("kind", ""))

    def refund(self, *, provider_ref: str, amount_minor: int | None = None) -> str:
        self.refunds.append({"ref": provider_ref, "amount_minor": amount_minor})
        return f"fake_re_{len(self.refunds)}"

    def payout(self, *, amount_minor: int, currency: str, destination: str, memo: str, idempotency_key: str) -> str:
        self.payouts.append({"amount_minor": amount_minor, "currency": currency, "destination": destination,
                             "memo": memo, "idempotency_key": idempotency_key})
        return f"fake_po_{len(self.payouts)}"
