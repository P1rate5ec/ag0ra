"""Where exam items live. Items never leave the group: encrypted at rest under a per-group key.

`ExamStore` is the interface. `LocalEncryptedStore` (default) keeps AES-256-GCM ciphertext in Agora's DB under a
key derived per group (`key_ref`). `GroupServerStore` is the target design: items live on the group's own
workspace bucket (workspaces storage API, S3-compatible) and Agora keeps only a reference; items are encrypted with the
same per-group key before upload.
"""
from __future__ import annotations

import json
import os
import secrets
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import HTTPException
from sqlalchemy.orm import Session

from .models import ExamBlob


def key_ref_for(group_id: str) -> str:
    return f"hkdf:v1:{group_id}"


def _group_key(key_ref: str) -> bytes:
    raw = os.environ.get("AGORA_HOUSEEXAM_MASTER_KEY", "").encode()
    if not raw:
        from agora.core.config import get_settings

        raw = ("dev-houseexam|" + get_settings().internal_webhook_secret).encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"agora-houseexam", info=key_ref.encode()).derive(raw)


class ExamStore(Protocol):
    kind: str

    def put(self, db: Session, group_id: str, payload: dict) -> str: ...
    def get(self, db: Session, group_id: str, ref: str) -> dict: ...
    def delete(self, db: Session, group_id: str, ref: str) -> None: ...


class LocalEncryptedStore:
    kind = "local"

    def put(self, db: Session, group_id: str, payload: dict) -> str:
        ref = key_ref_for(group_id)
        nonce = os.urandom(12)
        blob = ExamBlob(group_id=group_id, nonce=nonce, key_ref=ref,
                        ciphertext=AESGCM(_group_key(ref)).encrypt(nonce, json.dumps(payload).encode(), group_id.encode()))
        db.add(blob)
        db.flush()
        return blob.id

    def get(self, db: Session, group_id: str, ref: str) -> dict:
        blob = db.get(ExamBlob, ref)
        if blob is None or blob.group_id != group_id:
            raise LookupError("item content not found")
        return json.loads(AESGCM(_group_key(blob.key_ref)).decrypt(blob.nonce, blob.ciphertext, group_id.encode()))

    def delete(self, db: Session, group_id: str, ref: str) -> None:
        blob = db.get(ExamBlob, ref)
        if blob is not None and blob.group_id == group_id:
            db.delete(blob)


class ExamStoreUnavailable(HTTPException):
    """Storage backend down (503; callers may retry). Never carries item content."""

    def __init__(self, why: str):
        super().__init__(status_code=503, detail=why)


class GroupServerStore:
    """Items stored in the group's own workspace bucket (workspaces storage API); Agora keeps only a reference.

    Each item is encrypted with the same per-group AES-256-GCM key as `LocalEncryptedStore` BEFORE upload, so the
    storage server (and anyone holding its S3 credentials) sees ciphertext only. Object: `houseexam/<random>.bin`
    holding `AGX1 || nonce(12) || ciphertext`; the AAD binds group id and object key, so a blob cannot be swapped to
    another group or item. Ref stored in Agora: `ws:<workspace_id>:<object key>`.
    """
    kind = "group_server"
    MAGIC = b"AGX1"

    def __init__(self, workspace: dict | None = None):
        self.workspace = workspace  # kept for backwards compatibility; the live workspace is looked up per call

    @staticmethod
    def _ws_api():
        from agora.modules.workspaces import api as ws_api  # lazy: cross-module, may be absent

        return ws_api

    @staticmethod
    def _parse(ref: str) -> tuple[str, str]:
        kind, _, rest = ref.partition(":")
        wid, _, key = rest.partition(":")
        if kind != "ws" or not wid or not key.startswith("houseexam/"):
            raise LookupError("item content not found")
        return wid, key

    def put(self, db: Session, group_id: str, payload: dict) -> str:
        from agora.core.errors import BadRequest
        from agora.modules.workspaces.storage import QuotaExceeded, StorageError

        key = f"houseexam/{secrets.token_hex(16)}.bin"
        nonce = os.urandom(12)
        ct = AESGCM(_group_key(key_ref_for(group_id))).encrypt(nonce, json.dumps(payload).encode(),
                                                                f"{group_id}|{key}".encode())
        try:
            stored = self._ws_api().storage_put(db, group_id, key, self.MAGIC + nonce + ct)
        except LookupError:
            raise BadRequest("group-server storage needs a live group workspace") from None
        except QuotaExceeded:
            raise BadRequest("the group workspace's storage is full") from None
        except StorageError as exc:
            raise ExamStoreUnavailable("group workspace storage is unreachable") from exc
        return f"ws:{stored['workspace_id']}:{key}"

    def get(self, db: Session, group_id: str, ref: str) -> dict:
        from agora.modules.workspaces.storage import NotFoundInStorage, StorageError

        wid, key = self._parse(ref)
        try:
            raw = self._ws_api().storage_get(db, group_id, wid, key)
        except (LookupError, NotFoundInStorage):
            raise LookupError("item content not found") from None
        except StorageError as exc:
            raise ExamStoreUnavailable("group workspace storage is unreachable") from exc
        if not raw.startswith(self.MAGIC) or len(raw) < len(self.MAGIC) + 12 + 16:
            raise LookupError("item content is corrupt")
        nonce, ct = raw[4:16], raw[16:]
        try:
            plain = AESGCM(_group_key(key_ref_for(group_id))).decrypt(nonce, ct, f"{group_id}|{key}".encode())
        except InvalidTag:
            raise LookupError("item content failed authentication") from None
        return json.loads(plain)

    def delete(self, db: Session, group_id: str, ref: str) -> None:
        try:
            wid, key = self._parse(ref)
            self._ws_api().storage_delete(db, group_id, wid, key)
        except LookupError:
            return  # workspace gone: its bucket was wiped with it


def get_store(kind: str = "local") -> ExamStore:
    if kind == "group_server":
        return GroupServerStore()
    return LocalEncryptedStore()
