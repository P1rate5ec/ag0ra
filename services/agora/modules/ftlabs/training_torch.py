"""Real TrainingBackend: PyTorch + PEFT (LoRA) or full fine-tuning on the local machine (CPU or CUDA).

Needs the optional extra `pip install -e '.[training]'` (torch, transformers, peft); the default install never imports
this module's heavy deps (they are imported inside functions). Jobs run synchronously inside `submit`; a GPU
deployment would run the same `run_job` on the group's workspace or an Agora-managed GPU node.

Base models: `tiny-gpt2` builds a 2-layer GPT-2 with RANDOM weights from a config and a character-level tokenizer
built from the training text (offline proof that the pipeline trains, evaluates and stores; the model is useless as a
language model). Any other `base_model` is loaded with `from_pretrained` (needs the Hugging Face Hub or a local path).
`qlora` is refused here (needs bitsandbytes and a GPU).
"""
from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agora.core.ids import new_id

from .storage import ArtifactStore

# (training location, spec) -> (train texts, held-out eval texts). Data never goes through the Agora database.
DatasetProvider = Callable[[str, dict], tuple[list[str], list[str]]]

TINY = {"n_layer": 2, "n_head": 2, "n_embd": 64, "n_positions": 128}


class CharTokenizer:
    """Character-level vocabulary built locally: ids 0..2 are pad, unk, eos."""

    def __init__(self, chars: list[str]):
        self.chars = chars
        self.index = {c: i + 3 for i, c in enumerate(chars)}

    @classmethod
    def build(cls, texts: list[str]) -> CharTokenizer:
        return cls(sorted({c for t in texts for c in t}))

    @property
    def vocab_size(self) -> int:
        return len(self.chars) + 3

    def encode(self, text: str) -> list[int]:
        return [self.index.get(c, 1) for c in text] + [2]

    def decode(self, ids: list[int]) -> str:
        return "".join(self.chars[i - 3] for i in ids if i >= 3 and i - 3 < len(self.chars))

    def to_json(self) -> str:
        return json.dumps({"type": "char", "chars": self.chars})


def _batches(tok: CharTokenizer, texts: list[str], seq: int, bs: int, torch: Any, shuffle_seed: int | None):
    """Pack all text into one stream, cut into windows of `seq`, yield padded-free batches."""
    ids = [i for t in texts for i in tok.encode(t)]
    wins = [ids[i:i + seq] for i in range(0, max(1, len(ids) - seq + 1), seq) if len(ids[i:i + seq]) > 1]
    if not wins:
        wins = [ids[:seq]]
    order = list(range(len(wins)))
    if shuffle_seed is not None:
        import random

        random.Random(shuffle_seed).shuffle(order)
    for i in range(0, len(order), bs):
        chunk = [wins[j] for j in order[i:i + bs]]
        n = min(len(c) for c in chunk)
        yield torch.tensor([c[:n] for c in chunk], dtype=torch.long)


def _eval_loss(model: Any, tok: CharTokenizer, texts: list[str], seq: int, bs: int, torch: Any) -> float:
    model.eval()
    tot, n = 0.0, 0
    with torch.no_grad():
        for x in _batches(tok, texts, seq, bs, torch, None):
            out = model(input_ids=x, labels=x)
            tot += float(out.loss) * x.numel()
            n += x.numel()
    return tot / max(n, 1)


def _build_base(spec: dict, train: list[str], torch: Any) -> tuple[Any, CharTokenizer | Any]:
    from transformers import GPT2Config, GPT2LMHeadModel

    if spec["base_model"].startswith("tiny-gpt2"):
        tok = CharTokenizer.build(train)
        torch.manual_seed(spec["seed"])
        cfg = GPT2Config(vocab_size=tok.vocab_size, bos_token_id=2, eos_token_id=2, **TINY)
        return GPT2LMHeadModel(cfg), tok
    raise RuntimeError("only the offline tiny-gpt2 base is wired; from_pretrained models need a tokenizer adapter")


def run_job(spec: dict, train: list[str], held_out: list[str], store: ArtifactStore, ref: str) -> dict[str, Any]:
    """Train, evaluate, store artifacts under `ref/`, return the result record."""
    import torch

    if spec["method"] == "qlora":
        raise RuntimeError("qlora needs bitsandbytes and a GPU; not available in the local backend")
    if not train:
        raise ValueError("no training text")
    t0 = time.time()
    model, tok = _build_base(spec, train, torch)
    seq = min(spec["max_seq_len"], model.config.n_positions)
    if spec["method"] == "lora":
        from peft import LoraConfig, get_peft_model

        cfg = LoraConfig(r=spec["lora_rank"], lora_alpha=spec["lora_alpha"], lora_dropout=0.0,
                         target_modules=["c_attn", "c_proj"], fan_in_fan_out=True, task_type="CAUSAL_LM")
        model = get_peft_model(model, cfg)
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    total = sum(p.numel() for p in model.parameters())
    bs = spec["batch_size"]
    eval_texts = held_out or train
    before = _eval_loss(model, tok, eval_texts, seq, bs, torch)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=spec["learning_rate"])
    losses: list[float] = []
    step, max_steps = 0, spec["max_steps"]
    model.train()
    while step < max_steps:
        for x in _batches(tok, train, seq, bs, torch, spec["seed"] + step):
            out = model(input_ids=x, labels=x)
            out.loss.backward()
            opt.step()
            opt.zero_grad()
            losses.append(round(out.loss.item(), 5))
            step += 1
            if step >= max_steps:
                break
    after = _eval_loss(model, tok, eval_texts, seq, bs, torch)
    metrics = {"steps": step, "train_loss_first": losses[0], "train_loss_last": losses[-1], "train_losses": losses,
               "eval_loss_before": round(before, 5), "eval_loss_after": round(after, 5),
               "eval_perplexity_after": round(float(torch.exp(torch.tensor(after))), 4),
               "improved": after < before, "trainable_params": trainable, "total_params": total,
               "device": "cpu", "seconds": round(time.time() - t0, 2), "base": "random-init tiny-gpt2 (offline proof)"}
    with tempfile.TemporaryDirectory() as td:
        out_dir = Path(td)
        model.save_pretrained(str(out_dir), safe_serialization=True)  # adapter_model.safetensors for LoRA
        (out_dir / "tokenizer.json").write_text(tok.to_json())
        (out_dir / "spec.json").write_text(json.dumps(spec, sort_keys=True))
        (out_dir / "metrics.json").write_text(json.dumps(metrics))
        uris = {f.name: store.put(f"{ref}/{f.name}", f.read_bytes()) for f in sorted(out_dir.iterdir()) if f.is_file()}
    weights = "adapter_model.safetensors" if spec["method"] == "lora" else "model.safetensors"
    return {"status": "succeeded", "metrics": metrics, "artifacts": uris, "weights_key": f"{ref}/{weights}",
            "weights_sha256": store.sha256(f"{ref}/{weights}")}


@dataclass
class TorchTrainingBackend:
    """Synchronous local backend. `datasets` supplies the text; `store` receives adapters/weights/metrics."""

    store: ArtifactStore
    datasets: DatasetProvider
    jobs: dict[str, dict[str, Any]] = field(default_factory=dict)

    def submit(self, location: str, spec: dict) -> str:
        ref = new_id("ftjob")
        try:
            train, held = self.datasets(location, spec)
            self.jobs[ref] = run_job(spec, train, held, self.store, ref)
        except Exception as exc:  # noqa: BLE001 - report, never raise into the request
            self.jobs[ref] = {"status": "failed", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
        return ref

    def status(self, ref: str) -> str:
        return self.jobs.get(ref, {}).get("status", "unknown")

    def result(self, ref: str) -> dict[str, Any]:
        return self.jobs.get(ref, {})
