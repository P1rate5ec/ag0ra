"""Signing of passports. Ed25519 (public key published, anyone can verify) or HMAC-SHA256 (verify via Agora's endpoint).

Env: AGORA_PASSPORT_ED25519_SEED = base64 of a 32-byte seed (preferred);
     AGORA_PASSPORT_HMAC_KEY = secret string (fallback). With neither, an ephemeral per-process Ed25519 key is used
     and the signature is flagged `ephemeral: true`: fine for dev, worthless for third parties.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

_ephemeral: Ed25519PrivateKey | None = None


def canonical(doc: dict[str, Any]) -> bytes:
    """Canonical bytes signed: JSON with sorted keys, no spaces, UTF-8, `signature` member removed."""
    body = {k: v for k, v in doc.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()


def _ed_key() -> tuple[Ed25519PrivateKey, bool] | None:
    global _ephemeral
    seed = os.environ.get("AGORA_PASSPORT_ED25519_SEED")
    if seed:
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(seed)), False
    if os.environ.get("AGORA_PASSPORT_HMAC_KEY"):
        return None
    if _ephemeral is None:
        _ephemeral = Ed25519PrivateKey.generate()
    return _ephemeral, True


def _pub_b64(k: Ed25519PrivateKey) -> str:
    return base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


def public_key_info() -> dict[str, Any]:
    k = _ed_key()
    if k is None:
        return {"alg": "HS256", "public_key": None, "note": "HMAC: verify with POST /v1/passport/verify"}
    return {"alg": "Ed25519", "public_key": _pub_b64(k[0]), "key_id": _key_id(k[0]), "ephemeral": k[1]}


def _key_id(k: Ed25519PrivateKey) -> str:
    return hashlib.sha256(_pub_b64(k).encode()).hexdigest()[:16]


def sign(doc: dict[str, Any]) -> dict[str, Any]:
    msg = canonical(doc)
    k = _ed_key()
    if k is None:
        mac = hmac.new(os.environ["AGORA_PASSPORT_HMAC_KEY"].encode(), msg, hashlib.sha256).digest()
        return {"alg": "HS256", "value": base64.urlsafe_b64encode(mac).decode()}
    return {"alg": "Ed25519", "key_id": _key_id(k[0]), "value": base64.urlsafe_b64encode(k[0].sign(msg)).decode(), "ephemeral": k[1]}


def verify(doc: dict[str, Any]) -> bool:
    sig = doc.get("signature")
    if not isinstance(sig, dict) or not isinstance(sig.get("value"), str):
        return False
    msg = canonical(doc)
    try:
        raw = base64.urlsafe_b64decode(sig["value"])
        if sig.get("alg") == "HS256":
            key = os.environ.get("AGORA_PASSPORT_HMAC_KEY")
            return bool(key) and hmac.compare_digest(hmac.new(key.encode(), msg, hashlib.sha256).digest(), raw)
        k = _ed_key()
        if sig.get("alg") != "Ed25519" or k is None:
            return False
        Ed25519PublicKey.from_public_bytes(base64.b64decode(_pub_b64(k[0]))).verify(raw, msg)
        return True
    except (InvalidSignature, ValueError):
        return False
