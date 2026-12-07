"""Client reference for vault key recovery, `agora-vault-recovery/v1` (README.md "Key recovery").

Runs on CLIENTS only (the server never calls it); tests use it to act as clients and to make web test vectors.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from collections.abc import Callable

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .protocol import b64d, b64e

V = b"agora-vault-recovery/v1"
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
KEY_CHARS = 52  # 256 bits -> 52 base32 chars (last 4 bits zero)
GROUP = 4


# ---------- recovery key text form ----------

def _b32(data: bytes, nchars: int) -> str:
    bits = int.from_bytes(data, "big") << (nchars * 5 - len(data) * 8)
    return "".join(CROCKFORD[(bits >> (5 * (nchars - 1 - i))) & 31] for i in range(nchars))


def _checksum_group(key: bytes) -> str:
    digest = hashlib.sha256(V + b"|checksum" + key).digest()
    return _b32(digest[:3], 5)[:GROUP]  # first 20 bits


def format_recovery_key(key: bytes) -> str:
    if len(key) != 32:
        raise ValueError("recovery key must be 32 bytes")
    s = _b32(key, KEY_CHARS) + _checksum_group(key)
    return "-".join(s[i:i + GROUP] for i in range(0, len(s), GROUP))


def parse_recovery_key(text: str) -> bytes:
    s = "".join(text.split()).replace("-", "").upper().replace("I", "1").replace("L", "1").replace("O", "0")
    if len(s) != KEY_CHARS + GROUP or any(c not in CROCKFORD for c in s):
        raise ValueError("That does not look like a recovery key")
    bits = 0
    for c in s[:KEY_CHARS]:
        bits = (bits << 5) | CROCKFORD.index(c)
    if bits & 0xF:
        raise ValueError("That does not look like a recovery key")
    key = (bits >> 4).to_bytes(32, "big")
    if _checksum_group(key) != s[KEY_CHARS:]:
        raise ValueError("Recovery key has a typo (checksum does not match)")
    return key


# ---------- backup ----------

def _hkdf(key: bytes, label: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=V, info=V + b"|" + label).derive(key)


def key_check(key: bytes) -> str:
    return b64e(hmac.new(_hkdf(key, b"check"), V + b"|key-check", hashlib.sha256).digest())


def backup_aad(user_id: str) -> bytes:
    return V + b"|backup|" + user_id.encode()


def encrypt_backup(key: bytes, user_id: str, bundle: dict) -> dict:
    """Returns the PUT /v1/vault/keys/me/backup body."""
    nonce = os.urandom(12)
    ct = AESGCM(_hkdf(key, b"backup")).encrypt(nonce, json.dumps(bundle).encode(), backup_aad(user_id))
    return {"version": 1, "ciphertext": b64e(ct), "nonce": b64e(nonce), "key_check": key_check(key)}


def decrypt_backup(key: bytes, user_id: str, body: dict) -> dict:
    if not hmac.compare_digest(key_check(key), body["key_check"]):
        raise ValueError("wrong recovery key")
    pt = AESGCM(_hkdf(key, b"backup")).decrypt(b64d(body["nonce"]), b64d(body["ciphertext"]), backup_aad(user_id))
    return json.loads(pt)


# ---------- Shamir secret sharing over GF(2^8), AES polynomial x^8+x^4+x^3+x+1 ----------

def gf_mul(a: int, b: int) -> int:
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = ((a << 1) ^ 0x11B) if a & 0x80 else (a << 1)
        b >>= 1
    return r


def gf_inv(a: int) -> int:
    if a == 0:
        raise ZeroDivisionError("0 has no inverse")
    r = 1
    for _ in range(254):  # a^254 = a^-1
        r = gf_mul(r, a)
    return r


def split(secret: bytes, n: int, t: int, rand: Callable[[int], bytes] = os.urandom) -> list[bytes]:
    """n shares, any t recover. Share = [x] + y bytes, x = 1..n."""
    if not 2 <= t <= n <= 255:
        raise ValueError("need 2 <= t <= n <= 255")
    coeffs = [bytes([s]) + rand(t - 1) for s in secret]
    shares = []
    for x in range(1, n + 1):
        ys = bytearray()
        for c in coeffs:
            acc = 0
            for a in reversed(c):  # Horner
                acc = gf_mul(acc, x) ^ a
            ys.append(acc)
        shares.append(bytes([x]) + bytes(ys))
    return shares


def combine(shares: list[bytes]) -> bytes:
    xs = [s[0] for s in shares]
    if len(set(xs)) != len(xs) or 0 in xs or len({len(s) for s in shares}) != 1:
        raise ValueError("shares must have distinct non-zero x and equal length")
    out = bytearray()
    for i in range(1, len(shares[0])):
        acc = 0
        for j, sj in enumerate(shares):
            num, den = 1, 1
            for m, sm in enumerate(shares):
                if m != j:
                    num = gf_mul(num, sm[0])
                    den = gf_mul(den, sm[0] ^ sj[0])
            acc ^= gf_mul(sj[i], gf_mul(num, gf_inv(den)))
        out.append(acc)
    return bytes(out)


# ---------- share payloads and the safety code ----------

def share_payload(share: bytes, owner_id: str, t: int, check: str) -> bytes:
    """What gets wrapped (protocol.wrap_key) to a contact, and later re-wrapped to the requester's temp key."""
    return json.dumps({"v": 1, "owner_id": owner_id, "x": share[0], "t": t, "y": b64e(share[1:]),
                       "key_check": check}).encode()


def read_share_payload(raw: bytes) -> tuple[bytes, dict]:
    d = json.loads(raw)
    return bytes([d["x"]]) + b64d(d["y"]), d


def safety_code(temp_public_key_b64: str) -> str:
    """8 digits both sides compare out of band, so the server cannot swap in its own temp key unnoticed."""
    digest = hashlib.sha256(V + b"|verify" + b64d(temp_public_key_b64)).digest()
    n = int.from_bytes(digest[:4], "big") % 100_000_000
    return f"{n // 10_000:04d} {n % 10_000:04d}"
