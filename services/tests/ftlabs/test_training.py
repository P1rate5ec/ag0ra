import pytest

from agora.modules.ftlabs import training


def test_spec_and_estimate():
    spec = training.validate_spec({"method": "lora", "base_model": "llama-3-8b", "params_b": 8, "train_tokens_m": 50})
    assert spec["lora_rank"] == 16
    est = training.estimate(spec)
    full = training.estimate({**spec, "method": "full"})
    assert 0 < est["gpu_hours"] < full["gpu_hours"]
    with pytest.raises(ValueError):
        training.validate_spec({"method": "magic", "base_model": "x", "params_b": 1, "train_tokens_m": 1})
    with pytest.raises(ValueError):
        training.validate_spec({"method": "full", "base_model": "x", "params_b": 1, "train_tokens_m": 1, "gpu": "tpu"})
