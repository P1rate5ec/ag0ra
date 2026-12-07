"""Real fine-tuning proof. Skipped unless AGORA_LIVE_TRAINING=1 and torch/peft/transformers are installed.

Builds a 2-layer GPT-2 with random weights and a character vocabulary locally (no downloads), runs LoRA and full
fine-tunes for a few CPU steps, checks the loss fell, an evaluation ran, and artifacts are in the store.
"""
import json
import os

import pytest

from agora.modules.ftlabs import training
from agora.modules.ftlabs.storage import LocalArtifactStore

pytestmark = pytest.mark.skipif(os.environ.get("AGORA_LIVE_TRAINING") != "1", reason="set AGORA_LIVE_TRAINING=1")
pytest.importorskip("torch")
pytest.importorskip("peft")
pytest.importorskip("transformers")

TEXT = ("the protein folds into a stable helix. the enzyme binds its substrate. " * 12).split(". ")
TRAIN, HELD = [t + "." for t in TEXT[:-4]], [t + "." for t in TEXT[-4:]]


def spec(method: str, **kw):
    return training.validate_spec({"method": method, "base_model": "tiny-gpt2", "params_b": 0.0001, "train_tokens_m": 0.001,
                                   "learning_rate": 5e-3, "batch_size": 4, "max_seq_len": 64, "max_steps": 25,
                                   "lora_rank": 8, "lora_alpha": 16, "seed": 1, **kw})


@pytest.fixture
def backend(tmp_path):
    from agora.modules.ftlabs.training_torch import TorchTrainingBackend

    return TorchTrainingBackend(LocalArtifactStore(tmp_path / "artifacts"), lambda loc, s: (TRAIN, HELD))


def test_lora_trains_evaluates_and_stores(backend):
    ref = backend.submit("group_workspace", spec("lora"))
    assert backend.status(ref) == "succeeded", backend.result(ref)
    res = backend.result(ref)
    m = res["metrics"]
    assert m["steps"] == 25 and m["train_loss_last"] < m["train_loss_first"]
    assert m["eval_loss_after"] < m["eval_loss_before"] and m["improved"]
    assert m["trainable_params"] < m["total_params"] * 0.5  # only adapters train
    names = backend.store.list(ref)
    for f in ("adapter_model.safetensors", "adapter_config.json", "metrics.json", "tokenizer.json", "spec.json"):
        assert f"{ref}/{f}" in names, names
    assert json.loads(backend.store.get(f"{ref}/metrics.json"))["steps"] == 25
    assert res["weights_sha256"] == backend.store.sha256(f"{ref}/adapter_model.safetensors")


def test_full_finetune_writes_weights(backend):
    ref = backend.submit("group_workspace", spec("full", learning_rate=2e-3, max_steps=20))
    res = backend.result(ref)
    assert backend.status(ref) == "succeeded", res
    assert res["metrics"]["trainable_params"] == res["metrics"]["total_params"]
    assert f"{ref}/model.safetensors" in backend.store.list(ref) and res["metrics"]["improved"]


def test_qlora_and_bad_data_fail_cleanly(backend):
    ref = backend.submit("group_workspace", spec("qlora"))
    assert backend.status(ref) == "failed" and "bitsandbytes" in backend.result(ref)["error"]
    empty = type(backend)(backend.store, lambda loc, s: ([], []))
    assert empty.status(empty.submit("group_workspace", spec("lora"))) == "failed"
    assert backend.status("nope") == "unknown"


def test_job_through_the_ftlabs_api(backend, db, make_user, client):
    """The real backend plugs into POST /jobs: result and weights hash are stored on the job and returned."""
    from tests.conftest import auth
    from tests.ftlabs.test_flow import _setup

    _admin, expert, member, _out, g, lab, exam = _setup(db, make_user, client)
    staff = auth(expert, "ftlab_staff")
    eid = client.post(f"/v1/ftlabs/labs/{lab['id']}/engagements", json={"group_id": g.id, "goal": "g", "base_model": "tiny-gpt2"},
                      headers=auth(member)).json()["id"]
    client.post(f"/v1/ftlabs/engagements/{eid}/scope", json={"acceptance_exam_id": exam["id"], "acceptance_threshold": 0.9},
                headers=staff)
    client.post(f"/v1/ftlabs/engagements/{eid}/agree", headers=auth(member))
    client.post(f"/v1/ftlabs/engagements/{eid}/sources", json={"descriptor": {"name": "t", "kind": "text"}, "licence": "own-work",
                "consent_basis": "ours"}, headers=auth(member))
    training.set_backend(backend)
    try:
        j = client.post(f"/v1/ftlabs/engagements/{eid}/jobs", json={"spec": spec("lora")}, headers=staff).json()
    finally:
        training.set_backend(None)
    assert j["status"] == "succeeded" and j["result"]["metrics"]["improved"]
    assert len(j["result"]["weights_sha256"]) == 64
    assert client.get(f"/v1/ftlabs/engagements/{eid}", headers=auth(member)).json()["jobs"][0]["result"]["weights_sha256"]
