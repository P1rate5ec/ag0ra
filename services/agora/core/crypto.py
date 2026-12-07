"""Secrets at rest: `seal_secret` / `open_secret` with Fernet, key from `AGORA_SECRETS_KEY`.

In dev/test with no key set, a key is derived from `internal_webhook_secret` (production refuses to start
without AGORA_SECRETS_KEY, see Settings.problems). Values are prefixed "enc:v1:"; `open_secret` returns
unprefixed (legacy plaintext) values as they are, so existing rows keep working and get re-sealed on write.

Also: the KeyService abstraction for envelope encryption with keys outside the app database (bottom of file).
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets as _secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from cryptography.fernet import Fernet

from .config import get_settings

PREFIX = "enc:v1:"


def _fernet() -> Fernet:
    s = get_settings()
    key = s.secrets_key
    if not key:
        key = base64.urlsafe_b64encode(hashlib.sha256(("agora-secrets:" + s.internal_webhook_secret).encode()).digest()).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def seal_secret(plain: str) -> str:
    return PREFIX + _fernet().encrypt(plain.encode()).decode()


def open_secret(stored: str | None) -> str | None:
    if stored is None or not stored.startswith(PREFIX):
        return stored
    return _fernet().decrypt(stored[len(PREFIX):].encode()).decode()


def is_sealed(stored: str | None) -> bool:
    return bool(stored) and stored.startswith(PREFIX)


# ---- Key service (envelope encryption with keys outside the app database) --------------------------------------
# A record's data is encrypted under a random per-record data key (DEK). The DEK is stored only WRAPPED by a key
# that lives in a KeyService, never in the app database. Cryptographic erasure = `destroy(key_id)`: afterwards
# every copy of the wrapped DEK and ciphertext (backups, replicas, WAL) is unreadable. See
# docs/security/KEYS_AND_ERASURE.md for what this does and does not guarantee.
_KEY_ID = re.compile(r"^[A-Za-z0-9_-]{8,80}$")


class KeyServiceError(RuntimeError):
    pass


class KeyDestroyed(KeyServiceError):
    """The key no longer exists (cryptographically erased) or never existed in this key service."""


class KeyService(Protocol):
    name: str
    dev_only: bool  # True = must never be used in production (keys in process memory or in the app DB)

    def create_key(self) -> str:
        """Create a new key; return its id (safe to store in the DB, it is not key material)."""
        ...

    def wrap(self, key_id: str, dek: bytes, aad: bytes) -> str:
        """Encrypt a data key under `key_id`; returns an opaque string for the DB."""
        ...

    def unwrap(self, key_id: str, wrapped: str, aad: bytes) -> bytes:
        """Inverse of wrap. Raises KeyDestroyed when the key is gone, KeyServiceError on tampering."""
        ...

    def destroy(self, key_id: str) -> None:
        """Destroy the key for good (idempotent)."""
        ...


def _aes_wrap(kek: bytes, dek: bytes, aad: bytes) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    return "w1:" + base64.b64encode(nonce + AESGCM(kek).encrypt(nonce, dek, aad)).decode()


def _aes_unwrap(kek: bytes, wrapped: str, aad: bytes) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not wrapped.startswith("w1:"):
        raise KeyServiceError("unknown wrapped-key format")
    raw = base64.b64decode(wrapped[3:])
    try:
        return AESGCM(kek).decrypt(raw[:12], raw[12:], aad)
    except InvalidTag as exc:
        raise KeyServiceError("wrapped key does not authenticate") from exc


def _check_id(key_id: str) -> str:
    if not _KEY_ID.match(key_id or ""):
        raise KeyServiceError("bad key id")
    return key_id


@dataclass
class InMemoryKeyService:
    """Dev/tests only: keys live in this process and vanish on restart."""

    name: str = "memory"
    dev_only: bool = True
    keys: dict[str, bytes] = field(default_factory=dict)

    def create_key(self) -> str:
        kid = "k_" + _secrets.token_hex(16)
        self.keys[kid] = os.urandom(32)
        return kid

    def _kek(self, key_id: str) -> bytes:
        k = self.keys.get(_check_id(key_id))
        if k is None:
            raise KeyDestroyed("key destroyed or unknown")
        return k

    def wrap(self, key_id: str, dek: bytes, aad: bytes) -> str:
        return _aes_wrap(self._kek(key_id), dek, aad)

    def unwrap(self, key_id: str, wrapped: str, aad: bytes) -> bytes:
        return _aes_unwrap(self._kek(key_id), wrapped, aad)

    def destroy(self, key_id: str) -> None:
        self.keys.pop(_check_id(key_id), None)


@dataclass
class LocalFileKeyService:
    """One 32-byte key per file (mode 0600) in a directory (mode 0700) that is NOT the app database and must be
    kept out of database backups. For dev and self-hosting. Destroy overwrites the file once, fsyncs and unlinks it
    (on SSDs/copy-on-write filesystems an overwrite is not a guarantee; see KEYS_AND_ERASURE.md)."""

    directory: str
    name: str = "local_file"
    dev_only: bool = False

    def _dir(self) -> Path:
        d = Path(self.directory)
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        return d

    def _path(self, key_id: str) -> Path:
        return self._dir() / f"{_check_id(key_id)}.key"

    def create_key(self) -> str:
        kid = "k_" + _secrets.token_hex(16)
        fd = os.open(self._path(kid), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(os.urandom(32))
            fh.flush()
            os.fsync(fh.fileno())
        return kid

    def _kek(self, key_id: str) -> bytes:
        p = self._path(key_id)
        if p.is_symlink() or not p.is_file():
            raise KeyDestroyed("key destroyed or unknown")
        data = p.read_bytes()
        if len(data) != 32:
            raise KeyServiceError("corrupt key file")
        return data

    def wrap(self, key_id: str, dek: bytes, aad: bytes) -> str:
        return _aes_wrap(self._kek(key_id), dek, aad)

    def unwrap(self, key_id: str, wrapped: str, aad: bytes) -> bytes:
        return _aes_unwrap(self._kek(key_id), wrapped, aad)

    def destroy(self, key_id: str) -> None:
        p = self._path(key_id)
        if p.is_symlink():
            p.unlink()
            return
        if not p.exists():
            return
        fd = os.open(p, os.O_WRONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "wb") as fh:
            fh.write(os.urandom(32))
            fh.flush()
            os.fsync(fh.fileno())
        p.unlink()


# (method, path, json body or None, token) -> (status code, json body)
VaultTransport = Callable[[str, str, dict | None, str], tuple[int, dict]]


def httpx_vault_transport(addr: str, timeout_s: float = 10.0) -> VaultTransport:
    def call(method: str, path: str, body: dict | None, token: str) -> tuple[int, dict]:
        import httpx

        r = httpx.request(method, addr.rstrip("/") + path, json=body, timeout=timeout_s,
                          headers={"X-Vault-Token": token})
        try:
            data = r.json() if r.content else {}
        except ValueError:
            data = {}
        return r.status_code, data

    return call


@dataclass
class VaultTransitKeyService:
    """HashiCorp Vault / OpenBao transit engine: one transit key per record (derived=true so the AAD is bound as
    the derivation context). Key material never leaves Vault; destroy = allow deletion + DELETE the key.
    The same shape fits a cloud KMS (one key per record or per small batch, scheduled deletion)."""

    transport: VaultTransport
    token: str
    mount: str = "transit"
    prefix: str = "agora-"
    name: str = "vault_transit"
    dev_only: bool = False

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        status, data = self.transport(method, f"/v1/{self.mount}/{path}", body, self.token)
        if status == 404 or (status == 400 and "not found" in str(data).lower()):
            raise KeyDestroyed("key destroyed or unknown")
        if status >= 400:
            raise KeyServiceError(f"key service answered {status}")
        return data

    def _name(self, key_id: str) -> str:
        return self.prefix + _check_id(key_id)

    def create_key(self) -> str:
        kid = "k_" + _secrets.token_hex(16)
        self._call("POST", f"keys/{self._name(kid)}", {"type": "aes256-gcm96", "derived": True, "exportable": False})
        return kid

    def wrap(self, key_id: str, dek: bytes, aad: bytes) -> str:
        data = self._call("POST", f"encrypt/{self._name(key_id)}", {
            "plaintext": base64.b64encode(dek).decode(), "context": base64.b64encode(aad).decode()})
        return data["data"]["ciphertext"]

    def unwrap(self, key_id: str, wrapped: str, aad: bytes) -> bytes:
        data = self._call("POST", f"decrypt/{self._name(key_id)}", {
            "ciphertext": wrapped, "context": base64.b64encode(aad).decode()})
        return base64.b64decode(data["data"]["plaintext"])

    def destroy(self, key_id: str) -> None:
        try:
            self._call("POST", f"keys/{self._name(key_id)}/config", {"deletion_allowed": True})
            self._call("DELETE", f"keys/{self._name(key_id)}")
        except KeyDestroyed:
            return


@dataclass
class FakeVaultTransport:
    """In-memory stand-in for the Vault transit HTTP API (tests; no network). Implements the calls above."""

    keys: dict[str, dict] = field(default_factory=dict)
    calls: list[tuple[str, str]] = field(default_factory=list)
    token: str = "test-token"

    def __call__(self, method: str, path: str, body: dict | None, token: str) -> tuple[int, dict]:
        self.calls.append((method, path))
        if token != self.token:
            return 403, {"errors": ["permission denied"]}
        parts = path.split("/")  # ["", "v1", mount, op, name, (config)]
        op, name = parts[3], parts[4]
        k = self.keys.get(name)
        if op == "keys" and method == "POST" and len(parts) == 5:
            self.keys[name] = {"kek": os.urandom(32), "deletion_allowed": False}
            return 204, {}
        if k is None:
            return 404, {"errors": ["key not found"]}
        if op == "keys" and len(parts) == 6:
            k["deletion_allowed"] = bool((body or {}).get("deletion_allowed"))
            return 204, {}
        if op == "keys" and method == "DELETE":
            if not k["deletion_allowed"]:
                return 400, {"errors": ["deletion is not allowed for this key"]}
            del self.keys[name]
            return 204, {}
        ctx = base64.b64decode((body or {}).get("context", ""))
        try:
            if op == "encrypt":
                pt = base64.b64decode(body["plaintext"])  # type: ignore[index]
                return 200, {"data": {"ciphertext": "vault:v1:" + _aes_wrap(k["kek"], pt, ctx)}}
            if op == "decrypt":
                ct = body["ciphertext"].removeprefix("vault:v1:")  # type: ignore[index]
                return 200, {"data": {"plaintext": base64.b64encode(_aes_unwrap(k["kek"], ct, ctx)).decode()}}
        except KeyServiceError:
            return 400, {"errors": ["cipher: message authentication failed"]}
        return 405, {}


_key_service: KeyService | None = None


def key_service_kind() -> str:
    """The configured key service after resolving "auto" (memory in tests/dev without a key dir)."""
    s = get_settings()
    kind = (s.key_service or "auto").strip().lower()
    if kind == "auto":
        kind = "local_file" if s.key_dir else "memory"
    return kind


def build_key_service() -> KeyService:
    s = get_settings()
    kind = key_service_kind()
    if kind == "memory":
        if s.is_production:
            raise KeyServiceError("the in-memory key service is for dev/tests only")
        return InMemoryKeyService()
    if kind == "local_file":
        if not s.key_dir:
            raise KeyServiceError("AGORA_KEY_DIR is required for the local_file key service")
        return LocalFileKeyService(s.key_dir)
    if kind == "vault_transit":
        if not (s.vault_addr and s.vault_token):
            raise KeyServiceError("AGORA_VAULT_ADDR and AGORA_VAULT_TOKEN are required for vault_transit")
        return VaultTransitKeyService(httpx_vault_transport(s.vault_addr), s.vault_token, s.vault_transit_mount,
                                      s.vault_key_prefix)
    raise KeyServiceError(f"unknown AGORA_KEY_SERVICE {kind!r}")


def get_key_service() -> KeyService:
    global _key_service
    if _key_service is None:
        _key_service = build_key_service()
    return _key_service


def set_key_service(ks: KeyService | None) -> None:
    """Swap the key service (tests). None = rebuild from settings on next use."""
    global _key_service
    _key_service = ks
