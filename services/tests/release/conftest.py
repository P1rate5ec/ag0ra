import pytest

from agora.core import release


@pytest.fixture
def launch(monkeypatch):
    """The launch manifest exactly as a new environment gets it: no overrides, payments not activated."""
    monkeypatch.setenv("AGORA_FEATURES_ENABLED", "launch")
    monkeypatch.delenv("AGORA_PAYMENTS_ACTIVATED", raising=False)
    for key in list(__import__("os").environ):
        if key.startswith(("AGORA_FEATURE_", "AGORA_RELEASE_")):
            monkeypatch.delenv(key, raising=False)
    release.reload()
    yield monkeypatch
    release.reload()
