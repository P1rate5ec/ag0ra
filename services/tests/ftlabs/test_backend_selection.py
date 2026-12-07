"""The training backend is chosen by AGORA_FTLABS_BACKEND (fake by default)."""
from __future__ import annotations

import pytest

from agora.core.config import get_settings
from agora.modules.ftlabs import training


@pytest.fixture
def fresh(monkeypatch):
    training.set_backend(None)
    get_settings.cache_clear()
    yield monkeypatch
    training.set_backend(None)
    get_settings.cache_clear()


def test_default_is_fake(fresh):
    assert isinstance(training.get_backend(), training.FakeTrainingBackend)


def test_torch_by_setting(fresh, tmp_path):
    from agora.modules.ftlabs.training_torch import TorchTrainingBackend

    (tmp_path / "data" / "group_workspace").mkdir(parents=True)
    (tmp_path / "data" / "group_workspace" / "train.txt").write_text("a b\n\nc d\n")
    (tmp_path / "data" / "group_workspace" / "held_out.txt").write_text("e f\n")
    fresh.setenv("AGORA_FTLABS_BACKEND", "torch")
    fresh.setenv("AGORA_FTLABS_ARTIFACT_DIR", str(tmp_path / "art"))
    fresh.setenv("AGORA_FTLABS_DATASET_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    b = training.get_backend()
    assert isinstance(b, TorchTrainingBackend)  # torch itself is imported only when a job runs
    assert b.datasets("group_workspace", {}) == (["a b", "c d"], ["e f"])


def test_torch_without_dirs_is_an_error(fresh):
    fresh.setenv("AGORA_FTLABS_BACKEND", "torch")
    get_settings.cache_clear()
    with pytest.raises(LookupError, match="ARTIFACT_DIR"):
        training.get_backend()
