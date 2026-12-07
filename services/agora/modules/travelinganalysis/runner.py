"""Runner: executes an approved package next to the owner's data and returns a results table.

The control plane hands the runner the package id, code hash, manifest, data_ref and owner group, and gets back
{"columns", "rows", "evidence"}; it then enforces the schema and suppression, and the owner approves.
- `FakeRunner` (default with the fake Neutral Ground provider): a scripted table.
- `ContainerRunner` (AGORA_TA_RUNNER=container, or auto when AGORA_NEUTRALGROUND_PROVIDER=container): a stand-in for
  the data owner's machine on the same Docker host. It re-checks the stored archive against the sealed sha256,
  loads the owner's dataset (`store.py`), and runs `ground_job.py` as a one-shot sealed job
  (`neutralground.api.sealed_job`): archive at /in/a, data at /in/b (read-only), no network, read-only root,
  non-root, CPU/memory/pids/time limits; only /out/result.json comes back. Python packages only (the image is
  python:3.12-alpine); R and Julia need another image.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from . import ground_job, store

JOB_SOURCE = Path(ground_job.__file__).read_text(encoding="utf-8")
EXIT_REASONS = {4: "the entrypoint failed or timed out", 5: "output over max_bytes", 6: "unsafe or incomplete archive"}


class Runner(Protocol):
    name: str

    def run(self, package_id: str, code_sha256: str, manifest: dict, data_ref: str, owner_group_id: str = "") -> dict:
        """-> {"columns": [...], "rows": [[...]], "evidence": {...}}"""
        ...


@dataclass
class FakeRunner:
    name: str = "fake"
    table: dict = field(default_factory=lambda: {"columns": [], "rows": []})
    calls: list[dict] = field(default_factory=list)

    def run(self, package_id: str, code_sha256: str, manifest: dict, data_ref: str, owner_group_id: str = "") -> dict:
        self.calls.append({"package_id": package_id, "code_sha256": code_sha256, "data_ref": data_ref})
        return {**self.table, "evidence": {"runner": self.name, "network": "none (fake)", "code_sha256": code_sha256}}


class RunFailed(RuntimeError):
    def __init__(self, reason: str, evidence: dict) -> None:
        super().__init__(reason)
        self.evidence = evidence


@dataclass
class ContainerRunner:
    name: str = "container"
    timeout_s: int = field(default_factory=lambda: int(os.environ.get("AGORA_TA_TIMEOUT_S", "1800")))

    def command(self, manifest: dict) -> list[str]:
        if manifest.get("language") != "python":
            raise RunFailed("only python packages run on this runner", {"runner": self.name})
        max_bytes = int(manifest["output_schema"]["max_bytes"]) * 4 + 1024  # raw JSON may be wider than canonical
        return ["python", "-I", "-c", JOB_SOURCE, "/in/a/package.tar.gz", manifest["entrypoint"], "/in/b",
                "/out", "/work", str(max_bytes), str(self.timeout_s)]

    def run(self, package_id: str, code_sha256: str, manifest: dict, data_ref: str, owner_group_id: str = "",
            session: Any = None) -> dict:
        """`session`: the caller's DB session, so the Ground's "execution" kill-switch check runs in the caller's
        transaction instead of opening a second session (which on a shared connection would roll the caller back)."""
        from agora.modules.neutralground import api as ng_api

        archive = store.load_archive(package_id, code_sha256)  # raises if missing or not the sealed bytes
        data = store.load_dataset(owner_group_id, data_ref)
        res = ng_api.sealed_job({"a": {"package.tar.gz": archive}, "b": data}, self.command(manifest),
                                purpose="travelinganalysis", timeout_s=self.timeout_s + 60, db=session)
        evidence = {"runner": self.name, "ground": res["provider"], "image": res["image"], "status": res["status"],
                    "exit_code": res["exit_code"], "duration_ms": res["duration_ms"], "limits": res["limits"],
                    "network": res["limits"].get("network", "none"), "code_sha256_verified": code_sha256,
                    "data_files": len(data), "data_sha256": store.dataset_digest(data),
                    "ground_destroyed": res["destroyed"], "attested": res["attested"]}
        if res["status"] != "succeeded" or "result.json" not in res["outputs"]:
            reason = EXIT_REASONS.get(res["exit_code"] or 0, f"run {res['status']}")
            raise RunFailed(reason, {**evidence, "error": reason})
        try:
            table = json.loads(res["outputs"]["result.json"])
        except ValueError as exc:
            raise RunFailed("result is not JSON", {**evidence, "error": "result is not JSON"}) from exc
        if not isinstance(table, dict):
            raise RunFailed("result must be a JSON object", {**evidence, "error": "result must be a JSON object"})
        return {"columns": table.get("columns"), "rows": table.get("rows"), "evidence": evidence}


def _default() -> Runner:
    choice = os.environ.get("AGORA_TA_RUNNER", "auto").strip().lower()
    if choice == "container" or (choice == "auto" and os.environ.get("AGORA_NEUTRALGROUND_PROVIDER") == "container"):
        return ContainerRunner()
    return FakeRunner()


_runner: Runner | None = None


def get_runner() -> Runner:
    global _runner
    if _runner is None:
        _runner = _default()
    return _runner


def set_runner(r: Runner | None) -> None:
    global _runner
    _runner = r
