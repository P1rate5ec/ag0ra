"""Reference implementation of the Idea Vault end-to-end encryption protocol, `agora-vault/v1`.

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
"""
from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ALG = "x25519-hkdf-sha256-aes256gcm"
CONTENT_AAD = b"agora-vault/v1|content"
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
