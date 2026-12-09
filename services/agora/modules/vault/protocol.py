"""Reference implementation of the Idea Vault client-side encryption protocol, `agora-vault/v1`.

This code runs on CLIENTS (web, mobile, CLI). The server never calls `encrypt_entry`/`unwrap_key`; tests use
this module to act as clients. See README.md for the byte-exact specification.

- Identity key: X25519 key pair per user/device. Public key (32 bytes, base64) is registered at PUT /v1/vault/keys/me.
- Entry key K: 32 random bytes per entry.
- Content: AES-256-GCM(K, nonce 12 random bytes, aad=b"agora-vault/v1|content"); sha256 = SHA-256(plaintext) hex.
- Wrapping K to a recipient public key R (also used to wrap to oneself):
    e, E   = fresh ephemeral X25519 key pair
    ss     = X25519(e, R)
    kek    = HKDF-SHA256(ikm=ss, salt=E || R, info=b"agora-vault/v1|wrap", length=32)
    ct     = AES-256-GCM(kek, nonce 12 random bytes, K, aad=E || R)
    envelope = {"v": 1, "alg": "x25519-hkdf-sha256-aes256gcm", "epk": b64(E), "nonce": b64(nonce), "ct": b64(ct)}
- base64 is standard base64 with padding.
- Content commitment v2 (`commit_alg = "hmac-sha256-salted/v2"`, Kimi H3): salt = 32 random bytes,
  commitment = hex(HMAC-SHA256(key=salt, msg=b"agora-vault/v2|commit|" + plaintext)). The salt travels only inside
  `encrypted_meta` (`{"commit_salt": b64(salt), "title"?: ...}`, AES-256-GCM under K, aad=b"agora-vault/v1|meta"),
  so the stored commitment cannot be dictionary-tested without K. To prove content to a third party, reveal the
  plaintext and that one salt (`verify_commitment`). Legacy `commit_alg = "sha256"` is SHA-256(plaintext).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ALG = "x25519-hkdf-sha256-aes256gcm"
CONTENT_AAD = b"agora-vault/v1|content"
META_AAD = b"agora-vault/v1|meta"
COMMIT_V2 = "hmac-sha256-salted/v2"
COMMIT_DOMAIN = b"agora-vault/v2|commit|"
SALT_LEN = 32
WRAP_INFO = b"agora-vault/v1|wrap"


def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode()


def b64d(s: str) -> bytes:
    return base64.b64decode(s)


def _raw_pub(pub: X25519PublicKey) -> bytes:
    return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def generate_keypair() -> tuple[X25519PrivateKey, str]:
    """Returns (private key, base64 public key)."""
    priv = X25519PrivateKey.generate()
    return priv, b64e(_raw_pub(priv.public_key()))


def is_valid_public_key(b64: str) -> bool:
    try:
        raw = b64d(b64)
        X25519PublicKey.from_public_bytes(raw)
        return len(raw) == 32
    except Exception:  # noqa: BLE001
        return False


def _kek(shared: bytes, epk: bytes, rpk: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=epk + rpk, info=WRAP_INFO).derive(shared)


def wrap_key(entry_key: bytes, recipient_pub_b64: str) -> dict:
    rpk = b64d(recipient_pub_b64)
    eph = X25519PrivateKey.generate()
    epk = _raw_pub(eph.public_key())
    kek = _kek(eph.exchange(X25519PublicKey.from_public_bytes(rpk)), epk, rpk)
    nonce = os.urandom(12)
    ct = AESGCM(kek).encrypt(nonce, entry_key, epk + rpk)
    return {"v": 1, "alg": ALG, "epk": b64e(epk), "nonce": b64e(nonce), "ct": b64e(ct)}


def unwrap_key(envelope: dict, priv: X25519PrivateKey) -> bytes:
    epk, rpk = b64d(envelope["epk"]), _raw_pub(priv.public_key())
    kek = _kek(priv.exchange(X25519PublicKey.from_public_bytes(epk)), epk, rpk)
    return AESGCM(kek).decrypt(b64d(envelope["nonce"]), b64d(envelope["ct"]), epk + rpk)


def encrypt_entry(plaintext: bytes, owner_pub_b64: str) -> tuple[dict, bytes]:
    """Client-side: returns (request body for POST /v1/vault/entries, entry key K)."""
    k = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    ct = AESGCM(k).encrypt(nonce, plaintext, CONTENT_AAD)
    body = {"ciphertext": b64e(ct), "nonce": b64e(nonce), "sha256": hashlib.sha256(plaintext).hexdigest(),
            "owner_wrapped_key": wrap_key(k, owner_pub_b64)}
    return body, k


def decrypt_entry(ciphertext_b64: str, nonce_b64: str, entry_key: bytes) -> bytes:
    return AESGCM(entry_key).decrypt(b64d(nonce_b64), b64d(ciphertext_b64), CONTENT_AAD)


def commitment(plaintext: bytes, salt: bytes) -> str:
    """v2 content commitment: hex HMAC-SHA256 keyed with the entry's secret 32-byte salt."""
    if len(salt) != SALT_LEN:
        raise ValueError("commit salt must be 32 bytes")
    return hmac.new(salt, COMMIT_DOMAIN + plaintext, hashlib.sha256).hexdigest()


def verify_commitment(commit_hex: str, plaintext: bytes, salt: bytes, commit_alg: str = COMMIT_V2) -> bool:
    """Check a revealed (plaintext, salt) against a stored commitment. Legacy "sha256" ignores the salt."""
    if commit_alg == "sha256":
        expected = hashlib.sha256(plaintext).hexdigest()
    elif commit_alg == COMMIT_V2 and len(salt) == SALT_LEN:
        expected = commitment(plaintext, salt)
    else:
        return False
    return hmac.compare_digest(expected, commit_hex.lower())


def encrypt_meta(meta: dict, entry_key: bytes) -> dict:
    nonce = os.urandom(12)
    return {"nonce": b64e(nonce), "ct": b64e(AESGCM(entry_key).encrypt(nonce, json.dumps(meta).encode(), META_AAD))}


def decrypt_meta(meta: dict, entry_key: bytes) -> dict:
    return json.loads(AESGCM(entry_key).decrypt(b64d(meta["nonce"]), b64d(meta["ct"]), META_AAD))


def encrypt_entry_v2(plaintext: bytes, owner_pub_b64: str, title: str | None = None) -> tuple[dict, bytes]:
    """Client-side, current protocol: like encrypt_entry but with the salted commitment (salt inside encrypted_meta)."""
    body, k = encrypt_entry(plaintext, owner_pub_b64)
    salt = os.urandom(SALT_LEN)
    meta: dict = {"commit_salt": b64e(salt)} | ({"title": title} if title else {})
    body.update(sha256=commitment(plaintext, salt), commit_alg=COMMIT_V2, encrypted_meta=encrypt_meta(meta, k))
    return body, k
