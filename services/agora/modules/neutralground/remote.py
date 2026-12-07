"""RemoteGroundProvider: the API never touches Docker; every ground operation is an Ed25519-signed envelope sent to
a separate execution worker (`executor_worker.py`) on another host. See jobspec.py and
docs/security/EXECUTION_ISOLATION.md.

Inputs still pass through the API process in memory on their way to the worker (they are not written to the API
host's disk). Transport security (TLS / mTLS on a private network) is the deployment's job; envelope signatures
give integrity, expiry and single use, not confidentiality.
"""
from __future__ import annotations

import base64
import os
from collections.abc import Callable
from dataclasses import dataclass, field

from . import jobspec

Transport = Callable[[dict], dict]
ALLOW_HTTP_ENV = "AGORA_NEUTRALGROUND_EXECUTOR_ALLOW_HTTP"


class RemoteGroundError(RuntimeError):
    pass


@dataclass
class HttpExecutorTransport:
    """POST {url}/execute with the envelope as JSON (httpx). No retries: a refused or failed call is an error.
    In production the URL must be https (envelopes carry inputs in the clear) unless the operator states the link is an
    internal mTLS/WireGuard network with AGORA_NEUTRALGROUND_EXECUTOR_ALLOW_HTTP=1."""

    url: str
    timeout_s: float = 3700.0
    production: bool | None = None  # None: read from core settings

    def __post_init__(self) -> None:
        prod = self.production
        if prod is None:
            from agora.core.config import get_settings

            prod = get_settings().is_production
        allow = os.environ.get(ALLOW_HTTP_ENV, "").strip().lower() in ("1", "true", "yes", "on")
        scheme = self.url.split("://", 1)[0].lower() if "://" in self.url else ""
        if scheme != "https" and not (scheme == "http" and (allow or not prod)):
            raise RemoteGroundError(f"executor URL must be https in production (or set {ALLOW_HTTP_ENV}=1 for an "
                                    "internal mTLS/WireGuard link)")

    def __call__(self, envelope: dict) -> dict:
        import httpx

        r = httpx.post(self.url.rstrip("/") + "/execute", json=envelope, timeout=self.timeout_s)
        try:
            return r.json()
        except ValueError as exc:
            raise RemoteGroundError(f"execution worker answered {r.status_code}") from exc


@dataclass
class RemoteGroundProvider:
    transport: Transport
    signing_key: str
    image: str
    ttl_s: int = 300
    name: str = "remote"
    sent: list[str] = field(default_factory=list)  # ops sent (tests/evidence; no payloads)

    def _call(self, op: str, body: dict) -> dict:
        env = jobspec.sign(op, body, self.signing_key, self.ttl_s)
        self.sent.append(op)
        res = self.transport(env)
        if not isinstance(res, dict) or not res.get("ok"):
            raise RemoteGroundError(str((res or {}).get("error", "execution worker refused"))[:300])
        return res.get("result") or {}

    def provision(self, session_id: str, group_ids: list[str], ttl_days: int) -> dict:
        kind = "oneshot:" if session_id.startswith("oneshot:") else ""
        return self._call("provision", {"kind": kind, "ttl_days": int(ttl_days)})  # no session/group ids leave

    def destroy(self, ref: str) -> dict:
        return self._call("destroy", {"ref": ref})

    def stage(self, ref: str, slot: str, name: str, data: bytes) -> dict:
        return self._call("stage", {"ref": ref, "slot": slot, "name": name, "sha256": jobspec.sha256_hex(data),
                                    "data_b64": base64.b64encode(data).decode()})

    def run(self, ref: str, run_id: str, command: list[str], timeout_s: int | None = None, *,
            inputs: dict[str, list[str]] | None = None, inputs_exact: bool = False,
            output_schema: dict | None = None) -> dict:
        if inputs is None:
            raise RemoteGroundError("a remote run needs the approved input hashes")
        schema = output_schema or {"files": None, "max_total_bytes": 50 * 1024 * 1024}
        body = jobspec.run_body(ref, run_id, command, self.image, inputs, inputs_exact, schema,
                                int(timeout_s or 300))
        return self._call("run", body)

    def read_output(self, ref: str, run_id: str, name: str) -> bytes:
        res = self._call("read_output", {"ref": ref, "run_id": run_id, "name": name})
        data = base64.b64decode(res.get("data_b64", ""))
        if jobspec.sha256_hex(data) != res.get("sha256"):
            raise RemoteGroundError("output hash mismatch in transit")
        return data
