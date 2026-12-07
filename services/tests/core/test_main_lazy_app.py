"""`agora.main` must be importable without building the API app: split workers (`--only @exec`) import it for
`load_modules` and apply their own, narrower start check. Found on the test server 2026-12-06."""
from __future__ import annotations

import importlib
import sys

import pytest

from agora.core.config import get_settings


def _fresh_main(monkeypatch):
    monkeypatch.delitem(sys.modules, "agora.main", raising=False)
    return importlib.import_module("agora.main")


def test_import_does_not_run_production_refusal(monkeypatch):
    monkeypatch.setenv("AGORA_ENV", "production")  # many problems: fakes, dev secrets, sqlite
    get_settings.cache_clear()
    try:
        m = _fresh_main(monkeypatch)
        assert callable(m.load_modules)
        with pytest.raises(RuntimeError, match="unsafe settings"):
            _ = m.app  # the API itself still refuses, on first access (uvicorn agora.main:app)
    finally:
        get_settings.cache_clear()
        monkeypatch.delitem(sys.modules, "agora.main", raising=False)


def test_app_is_built_once_and_cached(monkeypatch):
    m = _fresh_main(monkeypatch)
    try:
        assert m.app is m.app
        with pytest.raises(AttributeError):
            _ = m.not_there
    finally:
        monkeypatch.delitem(sys.modules, "agora.main", raising=False)
