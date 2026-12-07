"""Shared helpers for the Neutral Ground app tests (referee, travelinganalysis, score, lookthenpay).

- `host_exec_job`: a `FakeDockerClient` job that really executes the command (our job scripts) as a host
  subprocess, with /in/a, /in/b, /out and /work rewritten to temporary host directories. Proves the job scripts
  without a Docker daemon; isolation itself is only proven by the live tests.
- `live_provider`: a real `ContainerGroundProvider` (Docker CLI) whose containers are named agora-ngapps-*.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from agora.modules.neutralground.config import NgSettings
from agora.modules.neutralground.container import ContainerGroundProvider
from agora.modules.neutralground.docker_client import ContainerSpec, DockerCLIClient

PATH_ARGS = ("/in/a", "/in/b", "/out", "/work")


def host_exec_job(spec: ContainerSpec, argv: list[str]) -> tuple[int, dict[str, bytes]]:
    mounts = {m.target: m.host_path for m in spec.mounts}
    with tempfile.TemporaryDirectory() as out, tempfile.TemporaryDirectory() as work:
        roots = {**mounts, "/out": out, "/work": work}

        def remap(a: str) -> str:
            for k in PATH_ARGS:
                if a == k or a.startswith(k + "/"):
                    return roots[k] + a[len(k):]
            return a

        cmd = [sys.executable if argv[0] == "python" else argv[0], *[remap(a) for a in argv[1:]]]
        p = subprocess.run(cmd, cwd=work, capture_output=True, timeout=120, check=False,
                           env={"PATH": os.environ.get("PATH", ""), "HOME": work, "TMPDIR": work})
        if p.returncode != 0:
            sys.stderr.write(p.stderr.decode(errors="replace")[-2000:])
        outputs = {str(f.relative_to(out)): f.read_bytes() for f in Path(out).rglob("*") if f.is_file()}
    return p.returncode, outputs


class NgappsProvider(ContainerGroundProvider):
    """Same hardening; containers are named agora-ngapps-<ref>-<run> so this lane's live tests are recognisable."""

    def build_spec(self, ref: str, run_id: str, timeout_s: int) -> ContainerSpec:
        spec = super().build_spec(ref, run_id, timeout_s)
        spec.name = f"agora-ngapps-{ref}-{run_id}"[:120]
        return spec


def live_enabled() -> bool:
    return (os.environ.get("AGORA_LIVE_DOCKER") == "1" and shutil.which("docker") is not None
            and DockerCLIClient().available())


live = pytest.mark.skipif(not live_enabled(), reason="set AGORA_LIVE_DOCKER=1 with a running Docker daemon")


def live_provider(tmp_path: Path, **kw: object) -> NgappsProvider:
    os.chmod(tmp_path, 0o755)  # pytest tmp dirs are 0700; bind sources live below them
    settings = NgSettings(work_dir=str(tmp_path / "ng"), memory_mb=256, timeout_s=120, **kw)  # type: ignore[arg-type]
    return NgappsProvider(DockerCLIClient(), settings)
