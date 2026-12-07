"""Artifact storage interface for training outputs (adapters, weights, metrics). Local filesystem implementation now;
an S3-compatible or Vultr Object Storage implementation can be added behind the same interface later."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol


class ArtifactStore(Protocol):
    def put(self, key: str, data: bytes) -> str: ...  # returns a URI
    def get(self, key: str) -> bytes: ...
    def list(self, prefix: str) -> list[str]: ...
    def sha256(self, key: str) -> str: ...


class LocalArtifactStore:
    """Files under `root`. Keys are relative, `/`-separated, and may not escape the root."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if not key or key.startswith("/") or not p.is_relative_to(self.root) or p == self.root:
            raise ValueError("invalid artifact key")
        return p

    def put(self, key: str, data: bytes) -> str:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return f"file://{p}"

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def list(self, prefix: str) -> list[str]:
        base = self._path(prefix) if prefix else self.root
        if not base.exists():
            return []
        return sorted(str(f.relative_to(self.root)) for f in base.rglob("*") if f.is_file())

    def sha256(self, key: str) -> str:
        return hashlib.sha256(self.get(key)).hexdigest()
