"""Scorer: what runs inside the sealed ground and produces the raw sheet.

- `FakeScorer` (default with the fake Neutral Ground provider): scripted values, nothing runs.
- `GroundScorer` (default when AGORA_NEUTRALGROUND_PROVIDER=container, or AGORA_SCORE_SCORER=ground): runs the
  model owner's entrypoint (`/in/a/<AGORA_SCORE_ENTRYPOINT>`, default `score.py`) against the data owner's
  staged files (`/in/b`) through `neutralground.api.run_job`, wrapped by `ground_job.py`, which validates the sheet
  against the agreed schema INSIDE the container and writes only `sheet.json`. The sheet leaves the ground only as
  a 2-of-2 Neutral Ground export; the control plane validates it again when it is released.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from sqlalchemy.orm import Session

from agora.core.errors import Conflict

from . import ground_job

_SRC = Path(ground_job.__file__).read_text(encoding="utf-8")
JOB_SOURCE = _SRC.split('"""', 2)[2].lstrip() if _SRC.startswith('"""') else _SRC  # docstring dropped: argv cap


class Scorer(Protocol):
    def score(self, session_id: str, metrics: list[str], schema: dict) -> dict: ...


@dataclass
class FakeScorer:
    values: dict = field(default_factory=dict)

    def score(self, session_id: str, metrics: list[str], schema: dict) -> dict:
        return {f["name"]: self.values.get(f["name"], f["min"]) for f in schema["fields"]}


@dataclass
class GroundScorer:
    """Runs the scoring job on the Neutral Ground session itself (`run_job`), so the run, its command hash and its
    output appear in the session's run list and audit, and the sheet is held as a pending 2-of-2 export."""

    entrypoint: str = field(default_factory=lambda: os.environ.get("AGORA_SCORE_ENTRYPOINT", "score.py"))
    timeout_s: int = field(default_factory=lambda: int(os.environ.get("AGORA_SCORE_TIMEOUT_S", "600")))

    def command(self, schema: dict) -> list[str]:
        import json

        return ["python", "-I", "-c", JOB_SOURCE, json.dumps(schema, separators=(",", ":")),
                f"/in/a/{self.entrypoint}", "/in/b", "/out", "/work", str(self.timeout_s)]

    def score(self, session_id: str, metrics: list[str], schema: dict) -> dict:
        raise Conflict("GroundScorer runs through score_on_ground")

    def score_on_ground(self, db: Session, session_id: str, user_id: str, schema: dict) -> dict:
        """-> {"run_id", "export_id", "sha256"} of the held sheet. Raises Conflict when no valid sheet came out."""
        from agora.modules.neutralground import api as ng_api

        run = ng_api.run_job(db, session_id, user_id, self.command(schema), "Score sheet (numbers only)",
                             self.timeout_s + 30)
        outs = run["outputs"]
        if run["status"] != "succeeded":
            reason = {3: "the sheet did not match the agreed schema", 4: "the scoring entrypoint failed"}.get(
                run["exit_code"], f"run {run['status']}")
            raise Conflict(f"score sheet rejected: {reason}")
        if [o["name"] for o in outs] != ["sheet.json"]:
            raise Conflict("score sheet rejected: the run must produce exactly sheet.json")
        return {"run_id": run["run_id"], "export_id": outs[0]["export_id"], "sha256": outs[0]["sha256"]}


def _default() -> Scorer:
    choice = os.environ.get("AGORA_SCORE_SCORER", "auto").strip().lower()
    if choice == "ground" or (choice == "auto" and os.environ.get("AGORA_NEUTRALGROUND_PROVIDER") == "container"):
        return GroundScorer()
    return FakeScorer()


_scorer: list[Scorer | None] = [None]


def get_scorer() -> Scorer:
    if _scorer[0] is None:
        _scorer[0] = _default()
    return _scorer[0]


def set_scorer(s: Scorer | None) -> None:
    _scorer[0] = s
