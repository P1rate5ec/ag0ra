"""Neutral Ground settings, read from AGORA_NEUTRALGROUND_* environment variables (module-local, like other
module tunables; core Settings is left alone). Defaults keep dev and tests on the in-memory fake provider."""
from __future__ import annotations

import os
import tempfile

from pydantic_settings import BaseSettings, SettingsConfigDict


class NgSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGORA_NEUTRALGROUND_", extra="ignore")

    provider: str = "fake"  # "fake" | "container"
    docker_bin: str = "docker"
    # Image the workload runs in. With image_digest set ("sha256:..."), the image is referenced as repo@digest,
    # so the Docker daemon refuses anything whose content does not match the pin.
    image: str = "python:3.12-alpine"
    image_digest: str = ""
    pull_missing: bool = True  # pull at provision time if the image is not local (only network use of the provider)
    run_user: str = "65534:65534"  # nobody:nogroup; never root
    cpus: float = 1.0
    memory_mb: int = 512
    pids_limit: int = 128
    nofile_limit: int = 256
    work_tmpfs_mb: int = 256
    out_tmpfs_mb: int = 50  # also the cap on everything a run can produce
    timeout_s: int = 300
    max_timeout_s: int = 3600
    max_output_files: int = 50
    max_input_mb: int = 200
    # Host directory for staged inputs and held outputs. The Docker daemon must see the same path (same host).
    work_dir: str = os.path.join(tempfile.gettempdir(), "agora-ng")
    # Executor: "local" = this process drives Docker (dev; in production only on an executor host, AGORA_ROLE=executor);
    # "remote" = the API sends Ed25519-signed job envelopes to a separate execution worker (executor_worker.py).
    executor: str = "local"
    executor_url: str = ""  # remote: base URL of the execution worker (private network + TLS, see EXECUTION_ISOLATION.md)
    job_signing_key: str = ""  # API side: Ed25519 private key, base64 of the raw 32-byte seed
    job_verify_key: str = ""  # executor side: Ed25519 public key, base64 of the raw 32 bytes
    job_ttl_s: int = 300  # how long a signed envelope may wait before the worker refuses it
    max_job_ttl_s: int = 900  # the worker refuses envelopes whose exp - iat is longer than this
    executor_bind: str = "127.0.0.1:8790"  # execution worker listen address (host:port)
    oneshot_max_age_s: int = 7200  # stale one-shot ground directories older than this are swept

    def image_pinned(self) -> bool:
        from agora.core.config import image_is_pinned

        return image_is_pinned(self.image, self.image_digest.strip())

    def image_ref(self) -> str:
        if self.image_digest:
            repo = self.image.split("@", 1)[0]
            return f"{repo}@{self.image_digest}"
        return self.image


def ng_settings() -> NgSettings:
    return NgSettings()
