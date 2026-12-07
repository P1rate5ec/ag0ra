"""Rosetta's works search never reaches OpenAlex in dev/test unless a setting says so."""
from __future__ import annotations

import pytest

from agora.core.config import get_settings
from agora.modules.rosetta import search


@pytest.fixture
def fresh(monkeypatch):
    search.set_client(None)
    get_settings.cache_clear()
    yield monkeypatch
    search.set_client(None)
    get_settings.cache_clear()


def test_default_is_offline(fresh):
    c = search.get_client()
    assert isinstance(c, search.FakeSearch) and c.search("anything", []) == []


@pytest.mark.parametrize("env", [{"AGORA_ROSETTA_SEARCH": "openalex"}, {"AGORA_INTEGRATIONS_LIVE": "1"}])
def test_openalex_by_setting(fresh, env):
    for k, v in env.items():
        fresh.setenv(k, v)
    get_settings.cache_clear()
    assert isinstance(search.get_client(), search.OpenAlexSearch)


def test_fake_wins_over_live_imports(fresh):
    fresh.setenv("AGORA_INTEGRATIONS_LIVE", "1")
    fresh.setenv("AGORA_ROSETTA_SEARCH", "fake")
    get_settings.cache_clear()
    assert isinstance(search.get_client(), search.FakeSearch)
