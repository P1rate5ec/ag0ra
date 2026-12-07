"""Payment provider interface. Providers never move money in tests: the FakeProvider is the default."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class WebhookError(Exception):
    """Signature missing/invalid, stale timestamp, or unparseable body."""


@dataclass
class CheckoutResult:
    provider_ref: str  # Stripe Checkout Session id / BTCPay invoice id
    url: str  # hosted checkout page; the web app redirects the payer here


@dataclass
class WebhookEvent:
    """Normalised webhook. kind: paid | expired | refunded | ignored."""

    kind: str
    provider_ref: str = ""
    checkout_id: str = ""  # our Checkout.id, echoed back via metadata / client_reference_id
    amount_minor: int | None = None
    currency: str = ""
    event_id: str = ""
    raw_type: str = ""
    extra: dict = field(default_factory=dict)


class PaymentProvider(Protocol):
    name: str

    def create_checkout(self, *, checkout_id: str, amount_minor: int, currency: str, description: str,
                        success_url: str, cancel_url: str, metadata: dict[str, str]) -> CheckoutResult: ...

    def parse_webhook(self, body: bytes, headers: dict[str, str]) -> WebhookEvent:
        """Verify the signature over the RAW body, then normalise. Raises WebhookError."""
        ...

    def refund(self, *, provider_ref: str, amount_minor: int | None = None) -> str: ...

    def payout(self, *, amount_minor: int, currency: str, destination: str, memo: str, idempotency_key: str) -> str:
        """Pay an external bill (for example the VPS provider) from the custodian. Returns provider ref."""
        ...
