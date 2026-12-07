import pytest


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("AGORA_KILL_SWITCHES", raising=False)
    monkeypatch.delenv("AGORA_TRIPWIRE_AUTOFREEZE", raising=False)


@pytest.fixture
def admin(make_user):
    return make_user("Admin", is_admin=True)
