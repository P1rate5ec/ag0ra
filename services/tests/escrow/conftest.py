import pytest

from agora.modules.escrow import compliance, providers


@pytest.fixture(autouse=True)
def _fresh_escrow():
    providers.set_providers()
    # wave-1 tests exercise the LEGACY Agora-key crypto mode; it is off by default in production config
    compliance.set_config(compliance.EscrowConfig(legacy_agora_key=True))
    yield
    providers.set_providers()
    compliance.set_config()
