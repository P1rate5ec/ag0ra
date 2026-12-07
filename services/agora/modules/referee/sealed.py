"""Referee runners that do not send the secrets anywhere.

- `LocalMatcherRunner`: the deterministic matcher (`matcher_job.answer`) in the API process, with vectors from
  `agora.core.embeddings` (the self-hosted model when AGORA_EMBEDDING_MODEL is set, else feature hashing).
  No network; the host can still read the secrets in memory.
- `GroundRefereeRunner`: the same matcher run as a sealed one-shot job on Neutral Ground
  (`neutralground.api.sealed_job`): both secrets mounted read-only at /in/a and /in/b, the approved questions as
  arguments, no network, read-only root, non-root, resource limits; it writes only /out/answer.json and the ground
  is destroyed right after. With the container provider this is a real Docker container on the Agora host
  (not confidential computing: `attested` stays False). Inside the container only feature hashing is available.
Both return raw text; the control plane (`service.run`) validates it strictly and then erases.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import matcher_job
from .runner import RunnerResult

JOB_SOURCE = Path(matcher_job.__file__).read_text(encoding="utf-8")


def matcher_params() -> dict:
    """Thresholds from AGORA_REFEREE_MATCH_YES / _NO / _STRICT_YES / _STRICT_NO / _MIN_TOKENS (optional)."""
    from agora.core.config import get_settings

    p: dict = {"dim": get_settings().embedding_dim}
    for key, env in (("yes", "YES"), ("no", "NO"), ("strict_yes", "STRICT_YES"), ("strict_no", "STRICT_NO"),
                     ("min_tokens", "MIN_TOKENS")):
        v = os.environ.get(f"AGORA_REFEREE_MATCH_{env}")
        if v:
            p[key] = float(v) if key != "min_tokens" else int(v)
    return p


@dataclass
class LocalMatcherRunner:
    name: str = "local-matcher"

    def run(self, questions: list[dict], secret_a: str, secret_b: str) -> RunnerResult:
        from agora.core.embeddings import get_embedder

        embedder = get_embedder()
        out = matcher_job.answer(questions, secret_a, secret_b, matcher_params(), embed=embedder.embed)
        return RunnerResult(raw=json.dumps(out), runner=self.name, attested=False,
                            evidence={"model": "local-matcher", "embedder": type(embedder).__name__})


@dataclass
class GroundRefereeRunner:
    name: str = "ground-matcher"
    timeout_s: int = 60
    last: dict = field(default_factory=dict)  # evidence of the last run (never secrets or answers)

    def command(self, questions: list[dict]) -> list[str]:
        qs = [{"id": q["id"], "text": q["text"]} for q in questions]  # screened and approved by both sides
        return ["python", "-I", "-c", JOB_SOURCE, json.dumps(qs), json.dumps(matcher_params()),
                "/in/a", "/in/b", "/out"]

    def run(self, questions: list[dict], secret_a: str, secret_b: str, session: Any = None) -> RunnerResult:
        """`session`: the caller's DB session, so the Ground's "execution" kill-switch check runs in the caller's
        transaction instead of opening a second session (which on a shared connection would roll the caller back)."""
        from agora.modules.neutralground import api as ng_api

        res = ng_api.sealed_job({"a": {"secret.txt": secret_a.encode()}, "b": {"secret.txt": secret_b.encode()}},
                                self.command(questions), purpose="referee", timeout_s=self.timeout_s,
                                output_files=["answer.json"], db=session)
        evidence = {"model": "local-matcher (hashing)", "ground": res["provider"], "image": res["image"],
                    "status": res["status"], "limits": res["limits"], "ground_destroyed": res["destroyed"]}
        self.last = evidence
        if res["status"] != "succeeded" or set(res["outputs"]) != {"answer.json"}:
            raise RuntimeError(f"sealed referee job {res['status']}")  # service records cannot_say and erases
        raw = res["outputs"]["answer.json"].decode("utf-8", errors="replace")
        return RunnerResult(raw=raw, runner=self.name, attested=res["attested"], evidence=evidence)
