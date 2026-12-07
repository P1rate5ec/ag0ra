"""GroundProvider: where the temporary third server actually comes from.

The control plane only talks to this interface. `FakeGroundProvider` (default, tests, dev) keeps state in
memory and touches no network. `ContainerGroundProvider` (`container.py`, AGORA_NEUTRALGROUND_PROVIDER=container)
runs each job in a locked-down Docker container on the Agora host. A provider that can also run jobs implements
`RunnableGround` (stage inputs, run, read a held output). Confidential-computing hardware with remote attestation
is still not built (see README).
"""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from agora.core.ids import new_id, utcnow


class GroundProvider(Protocol):
    name: str

    def provision(self, session_id: str, group_ids: list[str], ttl_days: int) -> dict:
        """Create the ground. Returns {"ref", "endpoint", "attested": bool, "attestation": dict | None}."""
        ...

    def destroy(self, ref: str) -> dict:
        """Destroy the ground and its disks. Returns {"destroyed": bool, "evidence": dict}."""
        ...


class RunnableGround(Protocol):
    """Optional extension: a ground that can hold inputs, run a job and hold its outputs for approval."""

    def stage(self, ref: str, slot: str, name: str, data: bytes) -> dict:
        """Store one input for slot "a" or "b" (mounted read-only). Returns {"sha256", "size"}."""
        ...

    def run(self, ref: str, run_id: str, command: list[str], timeout_s: int | None = None, *,
            inputs: dict[str, list[str]] | None = None, inputs_exact: bool = False,
            output_schema: dict | None = None) -> dict:
        """Run sealed. `inputs` = approved input hashes per slot (checked before running), `output_schema` =
        {files?, max_total_bytes?} (outputs outside it are dropped, status "output_rejected"). Returns {"status", "exit_code", "duration_ms", "outputs": [{name, sha256, size}], ...};
        outputs are held on the ground, never returned as bytes."""
        ...

    def read_output(self, ref: str, run_id: str, name: str) -> bytes:
        """Bytes of a held output; the control plane calls it only for a released export."""
        ...


FakeJob = Callable[[dict[str, bytes], list[str]], dict[str, bytes]]


@dataclass
class FakeGroundProvider:
    name: str = "fake"
    grounds: dict[str, dict] = field(default_factory=dict)
    fail_provision: bool = False
    job: FakeJob | None = None  # (inputs {"a/name": bytes}, command) -> outputs {name: bytes}

    def provision(self, session_id: str, group_ids: list[str], ttl_days: int) -> dict:
        if self.fail_provision:
            raise RuntimeError("fake provider: provisioning failed")
        ref = new_id("ground")
        self.grounds[ref] = {"session_id": session_id, "group_ids": list(group_ids), "alive": True}
        return {"ref": ref, "endpoint": f"fake://{ref}", "attested": False, "attestation": None}

    def destroy(self, ref: str) -> dict:
        g = self.grounds.get(ref)
        if g is None:
            return {"destroyed": True, "evidence": {"note": "already gone"}}
        g["alive"] = False
        at = utcnow().isoformat()
        digest = hashlib.sha256(f"fake-destroy|{ref}|{at}".encode()).hexdigest()
        return {"destroyed": True, "evidence": {"provider": self.name, "at": at, "digest": digest}}


    def stage(self, ref: str, slot: str, name: str, data: bytes) -> dict:
        self.grounds[ref].setdefault("inputs", {})[f"{slot}/{name}"] = data
        return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}

    def run(self, ref: str, run_id: str, command: list[str], timeout_s: int | None = None, *,
            inputs: dict[str, list[str]] | None = None, inputs_exact: bool = False,
            output_schema: dict | None = None) -> dict:
        g = self.grounds[ref]
        if inputs is not None:
            have = {slot: sorted(hashlib.sha256(d).hexdigest() for k, d in g.get("inputs", {}).items()
                                 if k.startswith(slot + "/")) for slot in ("a", "b")}
            for slot, want in ((sl, sorted(inputs.get(sl, []))) for sl in ("a", "b")):
                if (inputs_exact and have[slot] != want) or (not inputs_exact and not set(have[slot]) <= set(want)):
                    raise RuntimeError("staged inputs do not match the approved input hashes")
        outputs = self.job(dict(g.get("inputs", {})), command) if self.job else {}
        files = (output_schema or {}).get("files")
        cap = (output_schema or {}).get("max_total_bytes")
        if (files is not None and set(outputs) - set(files)) or (cap and sum(map(len, outputs.values())) > cap):
            g.setdefault("held", {})[run_id] = {}
            return {"status": "output_rejected", "exit_code": 0, "duration_ms": 0, "image": "fake", "outputs": []}
        g.setdefault("held", {})[run_id] = outputs
        return {"status": "succeeded", "exit_code": 0, "duration_ms": 0, "image": "fake",
                "outputs": [{"name": n, "sha256": hashlib.sha256(d).hexdigest(), "size": len(d)}
                            for n, d in outputs.items()]}

    def read_output(self, ref: str, run_id: str, name: str) -> bytes:
        return self.grounds[ref]["held"][run_id][name]


_provider: GroundProvider | None = None


def build_provider() -> GroundProvider:
    """From AGORA_NEUTRALGROUND_PROVIDER: "fake" (default) or "container" (Docker CLI on this host)."""
    from agora.core.config import get_settings

    from .config import ng_settings

    s = ng_settings()
    core = get_settings()
    if s.provider == "container":
        if core.is_production and not s.image_pinned():
            raise ValueError("production requires AGORA_NEUTRALGROUND_IMAGE pinned by digest (name@sha256:...)")
        if s.executor == "remote":
            from .remote import HttpExecutorTransport, RemoteGroundProvider

            if not (s.executor_url and s.job_signing_key):
                raise ValueError("remote executor needs AGORA_NEUTRALGROUND_EXECUTOR_URL and _JOB_SIGNING_KEY")
            return RemoteGroundProvider(HttpExecutorTransport(s.executor_url), s.job_signing_key, s.image_ref(),
                                        s.job_ttl_s)
        if s.executor != "local":
            raise ValueError(f"unknown AGORA_NEUTRALGROUND_EXECUTOR {s.executor!r}")
        if core.is_production and core.role.strip().lower() != "executor":
            raise ValueError("production: only an execution worker host (AGORA_ROLE=executor) may drive Docker")
        from .container import ContainerGroundProvider
        from .docker_client import DockerCLIClient

        return ContainerGroundProvider(DockerCLIClient(s.docker_bin), s)
    if s.provider != "fake":
        raise ValueError(f"unknown AGORA_NEUTRALGROUND_PROVIDER {s.provider!r}")
    return FakeGroundProvider()


def get_provider() -> GroundProvider:
    global _provider
    if _provider is None:
        _provider = build_provider()
    return _provider


def set_provider(p: GroundProvider | None) -> None:
    global _provider
    _provider = p
