"""Files of the stand-in "data owner machine" (same host as Agora for now).

- Package archives (`AGORA_TA_PACKAGE_DIR`, default `<tmp>/agora-ta/packages`): the requester uploads the code
  archive (tar.gz) whose sha256 must equal the sealed `code_sha256`. It stands in for the transfer to the owner's
  machine; the runner checks the hash again before every run.
- Datasets (`AGORA_TA_DATA_DIR`, default `<tmp>/agora-ta/data`): `<data dir>/<owner_group_id>/<data_ref>/...`,
  placed there by the data owner (an operator, today). Scoped by group, so a package can only name its owner's data.
Agora's database never holds archive or data bytes.
"""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
from pathlib import Path

SAFE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
MAX_ARCHIVE_MB = 50
MAX_DATA_MB = 200
MAX_DATA_FILES = 200


class StoreError(RuntimeError):
    pass


def _base(env: str, sub: str) -> Path:
    return Path(os.environ.get(env) or os.path.join(tempfile.gettempdir(), "agora-ta", sub))


def archive_path(package_id: str) -> Path:
    if not SAFE.match(package_id):
        raise StoreError("bad package id")
    return _base("AGORA_TA_PACKAGE_DIR", "packages") / f"{package_id}.tar.gz"


def save_archive(package_id: str, data: bytes, code_sha256: str) -> dict:
    if len(data) > MAX_ARCHIVE_MB * 1024 * 1024:
        raise StoreError("archive too large")
    sha = hashlib.sha256(data).hexdigest()
    if sha != code_sha256:
        raise StoreError("archive does not match the sealed code_sha256")
    path = archive_path(package_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.chmod(0o600)
    tmp.replace(path)
    return {"sha256": sha, "size": len(data)}


def load_archive(package_id: str, code_sha256: str) -> bytes:
    path = archive_path(package_id)
    if not path.is_file():
        raise StoreError("the code archive has not been uploaded")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != code_sha256:
        raise StoreError("stored archive no longer matches the sealed hash")
    return data


def has_archive(package_id: str) -> bool:
    try:
        return archive_path(package_id).is_file()
    except StoreError:
        return False


def dataset_dir(owner_group_id: str, data_ref: str) -> Path:
    if not SAFE.match(owner_group_id) or not SAFE.match(data_ref or "") or data_ref.startswith("."):
        raise StoreError("data_ref must name one of the owner's datasets")
    return _base("AGORA_TA_DATA_DIR", "data") / owner_group_id / data_ref


def load_dataset(owner_group_id: str, data_ref: str) -> dict[str, bytes]:
    """{relative name: bytes}. Regular files only (no symlinks), capped in count and size."""
    root = dataset_dir(owner_group_id, data_ref)
    if not root.is_dir():
        raise StoreError("dataset not found on the owner's machine")
    out: dict[str, bytes] = {}
    total = 0
    paths = sorted(Path(d) / f for d, _dirs, files in os.walk(root, followlinks=False) for f in files)
    for path in paths:
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if not all(SAFE.match(x) for x in rel.split("/")):
            raise StoreError(f"unsupported file name in dataset: {rel[:80]!r}")
        total += path.stat().st_size
        if len(out) >= MAX_DATA_FILES or total > MAX_DATA_MB * 1024 * 1024:
            raise StoreError("dataset too large for this runner")
        out[rel] = path.read_bytes()
    if not out:
        raise StoreError("dataset is empty")
    return out


def dataset_digest(files: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(name.encode() + b"\0" + hashlib.sha256(files[name]).hexdigest().encode() + b"\n")
    return h.hexdigest()
