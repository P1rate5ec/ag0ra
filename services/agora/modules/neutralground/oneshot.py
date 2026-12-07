"""One-shot sealed job: provision a ground, stage inputs, run one command, read its outputs, destroy the ground.

For modules whose OWN control plane is the release gate (Forgetful Referee: strict yes/no validation then erasure;
Traveling Analysis: schema checks, small-cell suppression and the data owner's approval; Look Then Pay: pass/fail
per assertion only). There is no session, manifest or 2-of-2 export here: the output bytes go back to the calling
module's code, never to a user, and the caller must apply its own gate before anything is shown. The ground is
destroyed in `finally`, so inputs and outputs do not outlive the call (files unlinked, not securely overwritten).
"""
from __future__ import annotations

import hashlib

from sqlalchemy.orm import Session

from agora.core.errors import Conflict
from agora.core.ids import new_id

from .guards import refuse_if_paused
from .provider import get_provider

MAX_OUTPUT_BYTES = 2_000_000


def sealed_job(inputs: dict[str, dict[str, bytes]], command: list[str], *, purpose: str,
               timeout_s: int | None = None, max_output_bytes: int = MAX_OUTPUT_BYTES,
               output_files: list[str] | None = None, db: Session | None = None) -> dict:
    """inputs: {"a": {name: bytes}, "b": {name: bytes}} (mounted read-only at /in/a and /in/b).
    Returns {"status", "exit_code", "duration_ms", "outputs": {name: bytes}, "provider", "attested", "image",
    "limits", "destroyed", "evidence"}. Outputs are read only when the job succeeded. The run is bound to exactly
    these input hashes and to the output schema (`output_files` if given, `max_output_bytes`); the "execution"
    kill switch refuses with 503 before anything is staged."""
    refuse_if_paused(db, "execution")
    p = get_provider()
    if not all(hasattr(p, m) for m in ("stage", "run", "read_output")):
        raise Conflict("this Neutral Ground provider cannot run jobs")
    info = p.provision(f"oneshot:{purpose[:40]}", [], 1)
    ref = info["ref"]
    res: dict = {}
    outputs: dict[str, bytes] = {}
    try:
        for slot, files in inputs.items():
            for name, data in files.items():
                p.stage(ref, slot, name, data)  # type: ignore[attr-defined]
        run_id = new_id("job")
        hashes = {slot: [hashlib.sha256(d).hexdigest() for d in files.values()] for slot, files in inputs.items()}
        schema = {"files": sorted(output_files) if output_files is not None else None,
                  "max_total_bytes": int(max_output_bytes)}
        res = p.run(ref, run_id, list(command), timeout_s,  # type: ignore[attr-defined]
                    inputs=hashes, inputs_exact=True, output_schema=schema)
        if res.get("status") == "succeeded":
            total = 0
            for o in res.get("outputs", []):
                total += int(o.get("size", 0))
                if total > max_output_bytes:
                    raise Conflict("sealed job produced too much output")
                outputs[o["name"]] = p.read_output(ref, run_id, o["name"])  # type: ignore[attr-defined]
    finally:
        ev = p.destroy(ref)
    return {"status": res.get("status", "error"), "exit_code": res.get("exit_code"),
            "duration_ms": res.get("duration_ms"), "outputs": outputs, "provider": getattr(p, "name", "?"),
            "attested": bool(info.get("attested")), "image": res.get("image"), "limits": res.get("limits", {}),
            "destroyed": bool(ev.get("destroyed")), "evidence": ev.get("evidence", {})}
