"""Execution worker: the only process that drives Docker in production. Runs on its own host (AGORA_ROLE=executor),
holds only the Ed25519 PUBLIC key, and acts on an envelope only after checking: signature, version/op, expiry and
time window, single use (job_id), and per op the data/code/schema hashes, the pinned image, the approved input
hashes and the budget. Run: `python -m agora.modules.neutralground.executor_worker` (stdlib HTTP server on
AGORA_NEUTRALGROUND_EXECUTOR_BIND; put TLS/mTLS and a firewall in front, see EXECUTION_ISOLATION.md).

Replay across restarts: an envelope issued before this worker started (minus jobspec.CLOCK_SKEW_S) is refused, so a
restart cannot re-open the single-use window; with AGORA_NEUTRALGROUND_EXECUTOR_STATE_DIR set, used job ids are also
appended (fsync'd) to a file there and reloaded at start.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import jobspec
from .config import NgSettings, ng_settings

log = logging.getLogger("agora.neutralground.executor")


class Refused(Exception):
    pass


def executor_problems(s: NgSettings, production: bool, role: str = "executor") -> list[str]:
    out = []
    if production and role.strip().lower() != "executor":
        out.append("the execution worker must run with AGORA_ROLE=executor")
    if not s.job_verify_key:
        out.append("AGORA_NEUTRALGROUND_JOB_VERIFY_KEY must be set on the execution worker")
    if s.job_signing_key:
        out.append("the execution worker must not hold AGORA_NEUTRALGROUND_JOB_SIGNING_KEY (API host only)")
    if production and s.provider != "container":
        out.append("the execution worker needs AGORA_NEUTRALGROUND_PROVIDER=container in production")
    if production and not s.image_pinned():
        out.append("AGORA_NEUTRALGROUND_IMAGE must be pinned by digest (name@sha256:...) in production")
    return out


@dataclass
class ExecutionWorker:
    provider: object  # a GroundProvider + RunnableGround (ContainerGroundProvider in production)
    verify_key: str
    image: str
    max_ttl_s: int = 900
    max_timeout_s: int = 3600
    max_input_bytes: int = 200 * 1024 * 1024
    clock: Callable[[], float] = time.time
    seen: dict[str, int] = field(default_factory=dict)  # job_id -> exp (replay cache)
    state_dir: str = ""  # optional: persist used job ids here (survives restarts)
    started_at: float = 0.0  # set at construction from clock(); envelopes issued earlier are refused
    _lock: threading.Lock = field(default_factory=threading.Lock)

    SEEN_FILE = "seen_jobs.jsonl"

    def __post_init__(self) -> None:
        self.started_at = self.started_at or self.clock()
        if self.state_dir:
            self._load_seen()

    def _seen_path(self) -> str:
        return os.path.join(self.state_dir, self.SEEN_FILE)

    def _load_seen(self) -> None:
        os.makedirs(self.state_dir, mode=0o700, exist_ok=True)
        now, live = self.clock(), {}
        try:
            with open(self._seen_path(), encoding="utf-8") as f:
                for line in f:
                    try:
                        rec = json.loads(line)
                        if isinstance(rec.get("j"), str) and int(rec.get("e", 0)) >= now:
                            live[rec["j"]] = int(rec["e"])
                    except (ValueError, AttributeError, TypeError):
                        continue  # a torn last line after a crash
        except FileNotFoundError:
            pass
        self.seen.update(live)
        tmp = self._seen_path() + ".tmp"  # compact: keep only unexpired ids
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(json.dumps({"j": j, "e": e}) + "\n" for j, e in live.items())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._seen_path())

    def _persist(self, job_id: str, exp: int) -> None:
        with open(self._seen_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps({"j": job_id, "e": exp}) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def _once(self, job_id: str, exp: int, iat: int) -> None:
        now = self.clock()
        if iat < self.started_at - jobspec.CLOCK_SKEW_S:
            raise Refused("envelope issued before this worker started")
        with self._lock:
            for k in [k for k, e in self.seen.items() if e < now]:
                del self.seen[k]
            if not isinstance(job_id, str) or job_id in self.seen:
                raise Refused("envelope already used")
            if self.state_dir:
                self._persist(job_id, exp)  # before acting: a crash mid-job must not make the id reusable
            self.seen[job_id] = exp

    def handle(self, envelope: dict) -> dict:
        """Verify and execute one envelope. Never raises: {"ok": true, "result"} or {"ok": false, "error"}."""
        try:
            env = jobspec.verify(envelope, self.verify_key, self.max_ttl_s, now=self.clock())
            self._once(env["job_id"], env["exp"], env["iat"])
            return {"ok": True, "result": getattr(self, "_op_" + env["op"])(env["body"])}
        except (jobspec.JobSpecError, Refused) as exc:
            log.warning("refused envelope: %s", exc)
            return {"ok": False, "error": f"refused: {exc}"}
        except Exception as exc:  # noqa: BLE001 - errors are answers; never echo inputs
            log.warning("job error: %s", type(exc).__name__)
            return {"ok": False, "error": f"error: {type(exc).__name__}"}

    # ---- ops ---------------------------------------------------------------------------------------------
    def _op_provision(self, body: dict) -> dict:
        sid = "oneshot:remote" if body.get("kind") == "oneshot:" else "remote-session"
        return self.provider.provision(sid, [], int(body.get("ttl_days", 1)))  # type: ignore[attr-defined]

    def _op_destroy(self, body: dict) -> dict:
        return self.provider.destroy(str(body["ref"]))  # type: ignore[attr-defined]

    def _op_stage(self, body: dict) -> dict:
        data = base64.b64decode(body.get("data_b64", ""))
        if len(data) > self.max_input_bytes:
            raise Refused("input too large")
        if jobspec.sha256_hex(data) != body.get("sha256"):
            raise Refused("input does not match its signed hash")
        return self.provider.stage(str(body["ref"]), str(body["slot"]), str(body["name"]), data)  # type: ignore[attr-defined]

    def _op_run(self, body: dict) -> dict:
        command, schema = body.get("command"), body.get("output_schema")
        if not isinstance(command, list) or jobspec.code_hash(command) != body.get("code_sha256"):
            raise Refused("command does not match its signed code hash")
        if not isinstance(schema, dict) or jobspec.schema_hash(schema) != body.get("output_schema_sha256"):
            raise Refused("output schema does not match its signed hash")
        if body.get("image") != self.image:
            raise Refused("job spec names a different image than this worker runs")
        budget, limits = body.get("budget") or {}, body.get("limits") or {}
        timeout = int(limits.get("timeout_s", 0))
        if budget.get("max_runs") != 1 or not 1 <= timeout <= min(self.max_timeout_s, int(budget.get("max_wall_s", 0))):
            raise Refused("limits/budget refused")
        cap = int(budget.get("max_output_bytes", 0))
        if not cap or int(schema.get("max_total_bytes") or 0) != cap:
            raise Refused("output budget does not match the schema")
        inputs = body.get("inputs")
        if not isinstance(inputs, dict):
            raise Refused("job spec has no input hashes")
        return self.provider.run(str(body["ref"]), str(body["run_id"]), command, timeout,  # type: ignore[attr-defined]
                                 inputs=inputs, inputs_exact=bool(body.get("inputs_exact")), output_schema=schema)

    def _op_read_output(self, body: dict) -> dict:
        data = self.provider.read_output(str(body["ref"]), str(body["run_id"]), str(body["name"]))  # type: ignore[attr-defined]
        return {"data_b64": base64.b64encode(data).decode(), "sha256": jobspec.sha256_hex(data)}


def build_worker() -> ExecutionWorker:
    from agora.core.config import get_settings

    from .container import ContainerGroundProvider
    from .docker_client import DockerCLIClient

    s, core = ng_settings(), get_settings()
    problems = executor_problems(s, core.is_production, core.role)
    if problems:
        raise SystemExit("unsafe executor settings: " + "; ".join(problems))
    provider = ContainerGroundProvider(DockerCLIClient(s.docker_bin), s)
    return ExecutionWorker(provider, s.job_verify_key, s.image_ref(), s.max_job_ttl_s, s.max_timeout_s,
                           s.max_input_mb * 1024 * 1024,
                           state_dir=os.environ.get("AGORA_NEUTRALGROUND_EXECUTOR_STATE_DIR", "").strip())


def make_handler(worker: ExecutionWorker, max_body: int) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            if self.path != "/execute" or not 0 < n <= max_body:
                self.send_error(404 if self.path != "/execute" else 413)
                return
            try:
                env = json.loads(self.rfile.read(n))
            except ValueError:
                self.send_error(400)
                return
            out = json.dumps(worker.handle(env)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, fmt: str, *args: object) -> None:  # no request bodies or paths with data in logs
            log.info("executor %s", self.command)

    return Handler


def main() -> None:  # pragma: no cover - needs a real host
    logging.basicConfig(level=logging.INFO)
    from agora.core.http import install_log_redaction

    install_log_redaction()
    worker = build_worker()
    s = ng_settings()
    host, _, port = s.executor_bind.rpartition(":")
    max_body = s.max_input_mb * 1024 * 1024 * 4 // 3 + 65536
    sweeper = getattr(worker.provider, "sweep_stale", None)
    if sweeper:
        sweeper(s.oneshot_max_age_s)  # leftovers of a previous crash
    ThreadingHTTPServer((host or "127.0.0.1", int(port)), make_handler(worker, max_body)).serve_forever()


if __name__ == "__main__":  # pragma: no cover
    main()
