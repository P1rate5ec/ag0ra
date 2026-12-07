"""Escrow providers are chosen by settings (fakes by default; Stripe Connect and Bitcoin Core by setting)."""
from __future__ import annotations

import pytest

from agora.core.config import get_settings
from agora.modules.escrow import compliance, providers


@pytest.fixture
def fresh(monkeypatch):
    providers.reset_providers()
    get_settings.cache_clear()
    yield monkeypatch
    providers.set_providers()
    get_settings.cache_clear()


def test_defaults_are_fakes(fresh):
    assert isinstance(providers.get_card_provider(), providers.FakeCardEscrow)
    assert isinstance(providers.get_chain_watcher(), providers.FakeChainWatcher)
    assert isinstance(providers.get_psbt_coordinator(), providers.FakePsbtCoordinator)


def test_stripe_connect_by_setting(fresh):
    from agora.modules.escrow.stripe_connect import StripeConnectEscrow

    fresh.setenv("AGORA_ESCROW_CARD_PROVIDER", "stripe")
    fresh.setenv("AGORA_ESCROW_STRIPE_SECRET_KEY", "sk_test_placeholder")
    fresh.setenv("AGORA_ESCROW_STRIPE_API_BASE", "http://stripe-mock.invalid")
    get_settings.cache_clear()
    card = providers.get_card_provider()
    assert isinstance(card, StripeConnectEscrow) and card.api == "http://stripe-mock.invalid/v1"


def test_stripe_without_key_is_an_error(fresh):
    fresh.setenv("AGORA_ESCROW_CARD_PROVIDER", "stripe")
    get_settings.cache_clear()
    with pytest.raises(LookupError, match="SECRET_KEY"):
        providers.get_card_provider()


def test_bitcoin_core_by_setting(fresh):
    from agora.modules.escrow.chain import CoreChainWatcher
    from agora.modules.escrow.psbt import MultisigPsbtCoordinator

    for k, v in {"CHAIN_PROVIDER": "bitcoin_core", "BTC_RPC_URL": "http://btc.invalid:18443", "BTC_RPC_USER": "u",
                 "BTC_RPC_PASSWORD": "p", "BTC_FEE_ADDRESS": "bcrt1qfeeplaceholder"}.items():
        fresh.setenv(f"AGORA_ESCROW_{k}", v)
    get_settings.cache_clear()
    compliance.set_config()
    try:
        assert isinstance(providers.get_chain_watcher(), CoreChainWatcher)  # built, nothing contacted
        assert isinstance(providers.get_psbt_coordinator(), MultisigPsbtCoordinator)
        assert compliance.get_config().btc_fee_address == "bcrt1qfeeplaceholder"
    finally:
        compliance.set_config()


def test_unknown_name_is_an_error(fresh):
    fresh.setenv("AGORA_ESCROW_CHAIN_PROVIDER", "lightning")
    get_settings.cache_clear()
    with pytest.raises(LookupError, match="unknown"):
        providers.get_chain_watcher()
