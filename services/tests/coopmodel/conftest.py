import pytest


@pytest.fixture(autouse=True)
def _flag_on(monkeypatch):
    monkeypatch.setenv("AGORA_FLAG_COOPMODEL", "1")
