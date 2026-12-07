"""The catalog and create routes use the server's provider when the client names none (review finding 1/10)."""
from agora.core.config import get_settings
from agora.modules.workspaces.router import default_provider
from tests.conftest import auth


def test_default_provider_by_environment(monkeypatch):
    assert default_provider() == "fake"
    monkeypatch.setenv("AGORA_ENV", "production")
    get_settings.cache_clear()
    assert default_provider() == "manual"
    monkeypatch.setenv("AGORA_WORKSPACES_ENABLE_REAL_PROVIDER", "1")
    monkeypatch.setenv("AGORA_WORKSPACES_VULTR_API_KEY", "test-only")
    get_settings.cache_clear()
    assert default_provider() == "vultr"
    get_settings.cache_clear()


def test_catalog_without_provider_names_the_default(client, make_user):
    me = make_user()
    r = client.get("/v1/workspaces/catalog", headers=auth(me))
    assert r.status_code == 200 and r.json()["provider"] == "fake"
    assert {t["id"] for t in r.json()["templates"]} >= {"notebooks", "files"}
