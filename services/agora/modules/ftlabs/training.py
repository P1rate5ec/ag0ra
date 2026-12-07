"""TrainingBackend interface, job spec validation and compute estimate. Real training lives in `training_torch.py`
(optional `.[training]` extra); the default backend is a fake that never trains."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from agora.core.ids import new_id

METHODS = ("lora", "qlora", "full")
GPU_PRESETS = {"a100-80g": 312e12, "h100-80g": 989e12, "l40s": 362e12}  # dense bf16 peak FLOP/s


def validate_spec(spec: dict) -> dict:
    """Job spec: {method, base_model, params_b, train_tokens_m, epochs, learning_rate, lora_rank?, lora_alpha?,
    batch_size, max_seq_len, gpu, gpus}. Raises ValueError."""
    method = spec.get("method")
    if method not in METHODS:
        raise ValueError(f"method must be one of {METHODS}")
    out = {
        "method": method, "base_model": str(spec.get("base_model", ""))[:200],
        "params_b": float(spec.get("params_b", 0)), "train_tokens_m": float(spec.get("train_tokens_m", 0)),
        "epochs": int(spec.get("epochs", 1)), "learning_rate": float(spec.get("learning_rate", 2e-4)),
        "batch_size": int(spec.get("batch_size", 8)), "max_seq_len": int(spec.get("max_seq_len", 4096)),
        "gpu": str(spec.get("gpu", "a100-80g")), "gpus": int(spec.get("gpus", 1)),
        "max_steps": int(spec.get("max_steps", 100)), "seed": int(spec.get("seed", 0)),
    }
    if method in ("lora", "qlora"):
        out["lora_rank"] = int(spec.get("lora_rank", 16))
        out["lora_alpha"] = int(spec.get("lora_alpha", 32))
    if not out["base_model"] or out["params_b"] <= 0 or out["train_tokens_m"] <= 0:
        raise ValueError("base_model, params_b and train_tokens_m are required")
    if not 1 <= out["epochs"] <= 20 or not 0 < out["learning_rate"] < 1 or not 1 <= out["gpus"] <= 512:
        raise ValueError("epochs 1..20, 0 < learning_rate < 1, gpus 1..512")
    if not 1 <= out["max_steps"] <= 1_000_000 or not 1 <= out["batch_size"] <= 4096 or not 1 <= out["max_seq_len"] <= 1_048_576:
        raise ValueError("max_steps 1..1000000, batch_size 1..4096, max_seq_len 1..1048576")
    if out["gpu"] not in GPU_PRESETS:
        raise ValueError(f"gpu must be one of {sorted(GPU_PRESETS)}")
    return out


def estimate(spec: dict, utilisation: float = 0.35) -> dict:
    """Rough compute: full fine-tune ~6*N*T FLOPs; LoRA/QLoRA ~4*N*T (no weight gradients for frozen base).
    Order-of-magnitude only."""
    n = spec["params_b"] * 1e9
    t = spec["train_tokens_m"] * 1e6 * spec["epochs"]
    flops = (6 if spec["method"] == "full" else 4) * n * t
    gpu_hours = flops / (GPU_PRESETS[spec["gpu"]] * utilisation) / 3600
    return {"flops": flops, "gpu_hours": round(gpu_hours, 2), "wall_hours": round(gpu_hours / spec["gpus"], 2),
            "assumed_utilisation": utilisation}


class TrainingBackend(Protocol):
    def submit(self, location: str, spec: dict) -> str: ...
    def status(self, ref: str) -> str: ...
    def result(self, ref: str) -> dict: ...  # {"status", "metrics", "artifacts", "weights_sha256"} or {}


@dataclass
class FakeTrainingBackend:
    jobs: dict[str, str] = field(default_factory=dict)

    def submit(self, location: str, spec: dict) -> str:
        ref = new_id("fakejob")
        self.jobs[ref] = "queued"
        return ref

    def status(self, ref: str) -> str:
        return self.jobs.get(ref, "unknown")

    def result(self, ref: str) -> dict:
        return {}


def directory_datasets(root: str):
    """Dataset provider for the torch backend: `<root>/<training_location>/train.txt` and `held_out.txt`, one
    example per line, staged on the training host by lab staff. Data never goes through the Agora database."""
    from pathlib import Path

    def read(location: str, name: str) -> list[str]:
        return [ln for ln in (Path(root) / location / name).read_text().splitlines() if ln.strip()]

    def load(location: str, spec: dict) -> tuple[list[str], list[str]]:
        return read(location, "train.txt"), read(location, "held_out.txt")

    return load


def backend_from_settings() -> TrainingBackend:
    """AGORA_FTLABS_BACKEND: fake (default) | torch (TorchTrainingBackend, needs the `.[training]` extra)."""
    from agora.core.config import get_settings

    s = get_settings()
    name = s.ftlabs_backend.strip().lower()
    if name == "fake":
        return FakeTrainingBackend()
    if name == "torch":
        if not (s.ftlabs_artifact_dir and s.ftlabs_dataset_dir):
            raise LookupError("AGORA_FTLABS_BACKEND=torch needs AGORA_FTLABS_ARTIFACT_DIR and AGORA_FTLABS_DATASET_DIR")
        from .storage import LocalArtifactStore
        from .training_torch import TorchTrainingBackend

        return TorchTrainingBackend(LocalArtifactStore(s.ftlabs_artifact_dir), directory_datasets(s.ftlabs_dataset_dir))
    raise LookupError(f"unknown AGORA_FTLABS_BACKEND {name!r} (fake | torch)")


_backend: list[TrainingBackend | None] = [None]


def get_backend() -> TrainingBackend:
    if _backend[0] is None:
        _backend[0] = backend_from_settings()
    return _backend[0]


def set_backend(b: TrainingBackend | None) -> None:
    """Tests: force a backend; None returns to selection from settings on next use."""
    _backend[0] = b
