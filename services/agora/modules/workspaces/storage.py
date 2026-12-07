"""Workspace object storage: one S3 bucket per workspace, quotas, presigned (direct) and proxied (in-process) access.

`WorkspaceStorage` holds all the rules (bucket naming, key checks, quota) on top of a small backend: `S3Client`
(s3.py, any S3-compatible server; proven against MinIO) or `MemoryBackend` (default; tests and dev).

Who can read a bucket: whoever holds the S3 credentials. When Agora's backend holds them (the setup here), Agora can
read what is stored, unlike the workspace's encrypted volume. So this area is opt-in and features that put data here
must say so or encrypt it first (House Exam does: AES-256-GCM before upload). Presigned URLs let a member's browser
talk to the storage server directly, so file bytes do not pass through Agora's API.

Quotas are enforced by Agora, not by S3: every proxied put and every presigned PUT checks current usage (a listing)
plus the declared size, and a presigned PUT signs `content-length` so the upload must be exactly that size. Two
presigned uploads issued at the same moment can together overshoot the quota by at most one object each; `usage()`
always reports the real total.

Env: `AGORA_WORKSPACE_S3_ENDPOINT` (empty = in-memory backend), `AGORA_WORKSPACE_S3_ACCESS_KEY`,
`AGORA_WORKSPACE_S3_SECRET_KEY`, `AGORA_WORKSPACE_S3_REGION` (default us-east-1), `AGORA_WORKSPACE_S3_PUBLIC_ENDPOINT`
(what browsers use in presigned URLs; default the endpoint), `AGORA_WORKSPACE_STORAGE_QUOTA_MB` (default 1024),
`AGORA_WORKSPACE_STORAGE_MAX_OBJECT_MB` (proxied put limit, default 50).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Protocol

from .s3 import S3Client, S3Error, S3Object

MB = 1024 * 1024
_KEY_BAD = re.compile(r"[\x00-\x1f\x7f\\]")


class StorageError(RuntimeError):
    pass


class QuotaExceeded(StorageError):
    pass


class NotFoundInStorage(StorageError, LookupError):
    pass


class Backend(Protocol):
    def bucket_exists(self, bucket: str) -> bool: ...
    def create_bucket(self, bucket: str) -> None: ...
    def delete_bucket(self, bucket: str) -> None: ...
    def put_object(self, bucket: str, key: str, data: bytes, content_type: str = ...) -> str: ...
    def get_object(self, bucket: str, key: str) -> bytes: ...
    def head_object(self, bucket: str, key: str) -> S3Object | None: ...
    def delete_object(self, bucket: str, key: str) -> None: ...
    def list_objects(self, bucket: str, prefix: str = "") -> list[S3Object]: ...
    def presign(self, method: str, bucket: str, key: str, expires: int = ..., headers: dict | None = None) -> str: ...


class MemoryBackend:
    """In-memory stand-in with the same surface as `S3Client` (presigned URLs are `memory://` placeholders)."""

    def __init__(self) -> None:
        self.buckets: dict[str, dict[str, bytes]] = {}

    def _b(self, bucket: str) -> dict[str, bytes]:
        if bucket not in self.buckets:
            raise S3Error("no such bucket", 404, "NoSuchBucket")
        return self.buckets[bucket]

    def bucket_exists(self, bucket: str) -> bool:
        return bucket in self.buckets

    def create_bucket(self, bucket: str) -> None:
        self.buckets.setdefault(bucket, {})

    def delete_bucket(self, bucket: str) -> None:
        if self.buckets.get(bucket):
            raise S3Error("bucket not empty", 409, "BucketNotEmpty")
        self.buckets.pop(bucket, None)

    def put_object(self, bucket: str, key: str, data: bytes, content_type: str = "") -> str:
        self._b(bucket)[key] = bytes(data)
        return str(len(data))

    def get_object(self, bucket: str, key: str) -> bytes:
        if key not in self._b(bucket):
            raise S3Error("s3 get object -> 404", 404, "NoSuchKey")
        return self._b(bucket)[key]

    def head_object(self, bucket: str, key: str) -> S3Object | None:
        data = self._b(bucket).get(key)
        return None if data is None else S3Object(key, len(data))

    def delete_object(self, bucket: str, key: str) -> None:
        self._b(bucket).pop(key, None)

    def list_objects(self, bucket: str, prefix: str = "") -> list[S3Object]:
        return [S3Object(k, len(v)) for k, v in sorted(self._b(bucket).items()) if k.startswith(prefix)]

    def presign(self, method: str, bucket: str, key: str, expires: int = 900, headers: dict | None = None) -> str:
        return f"memory://{bucket}/{key}?method={method}&expires={expires}"


@dataclass
class Usage:
    bucket: str
    used_bytes: int
    objects: int
    quota_bytes: int

    def as_dict(self) -> dict:
        return {"bucket": self.bucket, "used_bytes": self.used_bytes, "objects": self.objects,
                "quota_bytes": self.quota_bytes, "free_bytes": max(0, self.quota_bytes - self.used_bytes)}


def bucket_name(workspace_id: str) -> str:
    slug = re.sub(r"[^a-z0-9]", "", workspace_id.lower())[:40]
    if not slug:
        raise StorageError("bad workspace id")
    return f"agora-ws-{slug}"


def check_key(key: str) -> str:
    if not key or len(key) > 512 or key.startswith("/") or _KEY_BAD.search(key):
        raise StorageError("bad object key")
    if any(part in ("", ".", "..") for part in key.split("/")):
        raise StorageError("bad object key")
    return key


def _env_mb(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


class WorkspaceStorage:
    def __init__(self, backend: Backend, public_backend: Backend | None = None, quota_bytes: int | None = None,
                 max_object_bytes: int | None = None):
        self.backend = backend
        self.public_backend = public_backend or backend  # signs URLs with the host browsers use
        self.default_quota = quota_bytes or _env_mb("AGORA_WORKSPACE_STORAGE_QUOTA_MB", 1024) * MB
        self.max_object = max_object_bytes or _env_mb("AGORA_WORKSPACE_STORAGE_MAX_OBJECT_MB", 50) * MB

    @property
    def kind(self) -> str:
        return "memory" if isinstance(self.backend, MemoryBackend) else "s3"

    def _call(self, fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except S3Error as exc:
            if exc.status == 404:
                raise NotFoundInStorage(str(exc)) from None
            raise StorageError(str(exc)) from None

    def ensure(self, workspace_id: str) -> str:
        b = bucket_name(workspace_id)
        if not self._call(self.backend.bucket_exists, b):
            self._call(self.backend.create_bucket, b)
        return b

    def usage(self, workspace_id: str, quota_bytes: int | None = None) -> Usage:
        b = bucket_name(workspace_id)
        objs = self._call(self.backend.list_objects, b) if self._call(self.backend.bucket_exists, b) else []
        return Usage(b, sum(o.size for o in objs), len(objs), quota_bytes or self.default_quota)

    def _room(self, workspace_id: str, key: str, size: int, quota_bytes: int | None) -> str:
        b = self.ensure(workspace_id)
        u = self.usage(workspace_id, quota_bytes)
        existing = self._call(self.backend.head_object, b, key)
        if u.used_bytes - (existing.size if existing else 0) + size > u.quota_bytes:
            raise QuotaExceeded(f"workspace storage quota exceeded ({u.quota_bytes} bytes)")
        return b

    def put(self, workspace_id: str, key: str, data: bytes, content_type: str = "application/octet-stream",
            quota_bytes: int | None = None) -> dict:
        check_key(key)
        if len(data) > self.max_object:
            raise QuotaExceeded(f"object larger than {self.max_object} bytes; use a presigned upload")
        b = self._room(workspace_id, key, len(data), quota_bytes)
        etag = self._call(self.backend.put_object, b, key, data, content_type)
        return {"bucket": b, "key": key, "size": len(data), "etag": etag}

    def get(self, workspace_id: str, key: str) -> bytes:
        return self._call(self.backend.get_object, bucket_name(workspace_id), check_key(key))

    def delete(self, workspace_id: str, key: str) -> None:
        b = bucket_name(workspace_id)
        if self._call(self.backend.bucket_exists, b):
            self._call(self.backend.delete_object, b, check_key(key))

    def list(self, workspace_id: str, prefix: str = "") -> list[dict]:
        b = bucket_name(workspace_id)
        if not self._call(self.backend.bucket_exists, b):
            return []
        return [{"key": o.key, "size": o.size} for o in self._call(self.backend.list_objects, b, prefix)]

    def presign_get(self, workspace_id: str, key: str, expires: int = 900) -> str:
        b = bucket_name(workspace_id)
        if self._call(self.backend.head_object, b, check_key(key)) is None:
            raise NotFoundInStorage("object not found")
        return self.public_backend.presign("GET", b, key, expires)

    def presign_put(self, workspace_id: str, key: str, size: int, expires: int = 900,
                    quota_bytes: int | None = None) -> str:
        check_key(key)
        if size < 0:
            raise StorageError("size must be >= 0")
        b = self._room(workspace_id, key, size, quota_bytes)
        return self.public_backend.presign("PUT", b, key, expires, headers={"content-length": str(size)})

    def destroy(self, workspace_id: str) -> int:
        """Delete every object and the bucket (workspace ended). Returns the number of objects removed."""
        b = bucket_name(workspace_id)
        if not self._call(self.backend.bucket_exists, b):
            return 0
        objs = self._call(self.backend.list_objects, b)
        for o in objs:
            self._call(self.backend.delete_object, b, o.key)
        self._call(self.backend.delete_bucket, b)
        return len(objs)


_override: WorkspaceStorage | None = None
_memory: WorkspaceStorage | None = None


def set_storage(s: WorkspaceStorage | None) -> None:
    global _override
    _override = s


def get_storage() -> WorkspaceStorage:
    """S3 storage when `AGORA_WORKSPACE_S3_ENDPOINT` is set, otherwise the process-wide in-memory store."""
    global _memory
    if _override is not None:
        return _override
    endpoint = os.environ.get("AGORA_WORKSPACE_S3_ENDPOINT", "")
    if endpoint:
        ak, sk = os.environ.get("AGORA_WORKSPACE_S3_ACCESS_KEY", ""), os.environ.get("AGORA_WORKSPACE_S3_SECRET_KEY", "")
        if not ak or not sk:
            raise StorageError("AGORA_WORKSPACE_S3_ACCESS_KEY and _SECRET_KEY are required with an S3 endpoint")
        region = os.environ.get("AGORA_WORKSPACE_S3_REGION", "us-east-1")
        public = os.environ.get("AGORA_WORKSPACE_S3_PUBLIC_ENDPOINT", "")
        return WorkspaceStorage(S3Client(endpoint, ak, sk, region),
                                S3Client(public, ak, sk, region) if public else None)
    if _memory is None:
        _memory = WorkspaceStorage(MemoryBackend())
    return _memory
