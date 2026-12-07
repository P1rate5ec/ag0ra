"""SealedGround: the Look Then Pay room on Neutral Ground's container provider.

The seller's artifact (plaintext, for the check) is held on the Agora host outside the database
(`AGORA_LTP_HELD_DIR`, default `<tmp>/agora-ltp`), only after its sha256 matched the listing. The check runs
`check_job.py` as a one-shot sealed job (`neutralground.api.sealed_job`): artifact read-only at /in/a, no network,
read-only root, non-root, limits; only `results.json` ({assertion_id: bool}) comes back, and anything that is not
exactly the listed ids with booleans counts as every assertion failing. Wipe deletes the held artifact.
Not confidential computing: the Agora operator can read the held artifact.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agora.core.ids import new_id

from . import check_job

JOB_SOURCE = Path(check_job.__file__).read_text(encoding="utf-8")
SAFE = re.compile(r"^ltpg_[0-9a-f]{32}$")
MAX_ARTIFACT_MB = 200


class GroundError(RuntimeError):
    pass


@dataclass
class SealedGround:
    timeout_s: int = 300

    def _dir(self, session_id: str) -> Path:
        if not SAFE.match(session_id or ""):
            raise GroundError("bad ground id")
        base = os.environ.get("AGORA_LTP_HELD_DIR") or os.path.join(tempfile.gettempdir(), "agora-ltp")
        return Path(base) / session_id

    def open(self, listing_id: str, seller_id: str, buyer_id: str) -> str:
        sid = new_id("ltpg")
        d = self._dir(sid)
        d.mkdir(mode=0o700, parents=True)
        return sid

    def load(self, session_id: str, artifact_sha256: str, facts: dict[str, Any]) -> None:
        (self._dir(session_id) / "expected.sha256").write_text(artifact_sha256)

    def stage_artifact(self, session_id: str, data: bytes) -> dict:
        d = self._dir(session_id)
        if not d.is_dir():
            raise GroundError("ground is wiped")
        if len(data) > MAX_ARTIFACT_MB * 1024 * 1024:
            raise GroundError("artifact too large")
        sha = hashlib.sha256(data).hexdigest()
        if sha != (d / "expected.sha256").read_text().strip():
            raise GroundError("artifact does not match the listed sha256")
        path = d / "artifact"
        path.write_bytes(data)
        path.chmod(0o600)
        return {"sha256": sha, "size": len(data)}

    def facts(self, session_id: str) -> dict[str, Any]:
        return {}  # measured values never leave the room; use check()

    def check(self, session_id: str, assertions: list[dict], db: Any = None) -> dict[str, bool]:
        """`db`: the caller's session, so the Ground's "execution" kill-switch check reuses its transaction."""
        from agora.modules.neutralground import api as ng_api

        path = self._dir(session_id) / "artifact"
        ids = [str(a["id"]) for a in assertions]
        if not path.is_file():
            raise GroundError("the seller has not placed the artifact on the ground")
        cmd = ["python", "-I", "-c", JOB_SOURCE, json.dumps(assertions), "/in/a/artifact", "/out"]
        res = ng_api.sealed_job({"a": {"artifact": path.read_bytes()}}, cmd, purpose="lookthenpay",
                                timeout_s=self.timeout_s, db=db)
        try:
            raw = json.loads(res["outputs"]["results.json"]) if res["status"] == "succeeded" else None
        except (KeyError, ValueError):
            raw = None
        if (not isinstance(raw, dict) or set(raw) != set(ids) or set(res["outputs"]) != {"results.json"}
                or not all(isinstance(v, bool) for v in raw.values())):
            return dict.fromkeys(ids, False)
        return {i: raw[i] for i in ids}

    def wipe(self, session_id: str) -> dict:
        d = self._dir(session_id)
        existed = d.exists()
        shutil.rmtree(d, ignore_errors=True)
        return {"session_id": session_id, "wiped": not d.exists(), "existed": existed}
