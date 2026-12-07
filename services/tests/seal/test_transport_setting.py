"""Seal's external timestamp transport: offline unless AGORA_SEAL_TIMESTAMP_NETWORK is on; injection wins."""
from __future__ import annotations

import pytest

from agora.core.config import get_settings
from agora.modules.seal import timestamping


def test_default_has_no_network(monkeypatch):
    called = []
    monkeypatch.setattr(timestamping, "http_transport", lambda *a: called.append(a) or b"x")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="no transport"):
        timestamping._transport("POST", "https://tsa.example/tsr", b"q", {})
    assert called == []


def test_setting_selects_http_transport(monkeypatch):
    called = []
    monkeypatch.setattr(timestamping, "http_transport", lambda *a: called.append(a) or b"tsr")
    monkeypatch.setenv("AGORA_SEAL_TIMESTAMP_NETWORK", "true")
    get_settings.cache_clear()
    try:
        assert timestamping._transport("POST", "https://tsa.example/tsr", b"q", {}) == b"tsr"
        assert called and called[0][1] == "https://tsa.example/tsr"
        timestamping.set_transport(lambda *a: b"injected")
        assert timestamping._transport("GET", "u", None, {}) == b"injected"
    finally:
        timestamping.set_transport(None)
        get_settings.cache_clear()
