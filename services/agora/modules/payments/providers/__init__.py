"""Provider registry. Defaults to FakeProvider for everything; real adapters are used only when explicitly
configured through AGORA_PAYMENTS_* environment variables (none are configured anywhere in this repo)."""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from .base import CheckoutResult, PaymentProvider, WebhookError, WebhookEvent
from .fake import FakeProvider

__all__ = [
    "CheckoutResult",
    "FakeProvider",
    "PaymentProvider",
    "WebhookError",
    "WebhookEvent",
    "default_custodian",
    "get_provider",
    "payments_settings",
    "provider_for_method",
    "set_provider",
]


class PaymentsSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGORA_PAYMENTS_", env_file=".env", extra="ignore")

    card_provider: str = "fake"  # fake | stripe
    crypto_provider: str = "fake"  # fake | btcpay
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_api_base: str = "https://api.stripe.com"
    btcpay_url: str = ""
    btcpay_api_key: str = ""
    btcpay_store_id: str = ""
    btcpay_webhook_secret: str = ""
    fake_webhook_secret: str = "fake-webhook-secret"
    success_path: str = "/payments/return?status=success"
    cancel_path: str = "/payments/return?status=cancel"


@lru_cache
def payments_settings() -> PaymentsSettings:
    return PaymentsSettings()


_overrides: dict[str, PaymentProvider] = {}


def set_provider(name: str, provider: PaymentProvider | None) -> None:
    """Swap a provider by name ("fake" | "stripe" | "btcpay"); None removes the override (tests)."""
    if provider is None:
        _overrides.pop(name, None)
    else:
        _overrides[name] = provider


def get_provider(name: str) -> PaymentProvider:
    if name in _overrides:
        return _overrides[name]
    s = payments_settings()
    if name == "fake":
        _overrides["fake"] = FakeProvider(s.fake_webhook_secret)
        return _overrides["fake"]
    if name == "stripe":
        if not s.stripe_secret_key:
            raise LookupError("stripe is not configured")
        from .stripe import StripeProvider

        return StripeProvider(s.stripe_secret_key, s.stripe_webhook_secret, api_base=s.stripe_api_base)
    if name == "btcpay":
        if not (s.btcpay_url and s.btcpay_api_key and s.btcpay_store_id):
            raise LookupError("btcpay is not configured")
        from .btcpay import BTCPayProvider

        return BTCPayProvider(s.btcpay_url, s.btcpay_api_key, s.btcpay_store_id, s.btcpay_webhook_secret)
    raise LookupError(f"unknown provider {name}")


def provider_for_method(method: str) -> str:
    s = payments_settings()
    if method == "card":
        return s.card_provider
    if method == "crypto":
        return s.crypto_provider
    raise ValueError("method must be card or crypto")


def default_custodian(currency: str) -> str:
    """Who holds funds for a new wallet: the card partner for fiat, the crypto store for BTC/SATS."""
    return provider_for_method("crypto" if currency.upper() in {"BTC", "SATS"} else "card")
