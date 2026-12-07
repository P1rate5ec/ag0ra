"""Group-held keys: Agora stores only admins' PUBLIC X25519 keys and fingerprints.

Admins register an X25519 public key (raw 32 bytes, base64) or an `age1...` recipient string (age uses
X25519). Cloud-init on the group's server generates the disk passphrase and admin credentials there and
encrypts them to these recipients with `age`; Agora never sees the plaintext.
"""
from __future__ import annotations

import base64
import binascii
import hashlib

from agora.core.errors import BadRequest

_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(values: list[int]) -> int:
    gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for v in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if ((top >> i) & 1) else 0
    return chk


def _hrp_expand(hrp: str) -> list[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convertbits(data: bytes | list[int], frombits: int, tobits: int, pad: bool) -> list[int] | None:
    acc, bits, ret, maxv = 0, 0, [], (1 << tobits) - 1
    for value in data:
        acc = (acc << frombits) | value
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            ret.append((acc >> bits) & maxv)
    if pad and bits:
        ret.append((acc << (tobits - bits)) & maxv)
    elif not pad and (bits >= frombits or ((acc << (tobits - bits)) & maxv)):
        return None
    return ret


def to_age_recipient(raw: bytes) -> str:
    """Encode a raw X25519 public key as an age recipient (bech32, hrp "age")."""
    data = _convertbits(raw, 8, 5, True) or []
    values = _hrp_expand("age") + data
    pm = _polymod(values + [0] * 6) ^ 1
    checksum = [(pm >> 5 * (5 - i)) & 31 for i in range(6)]
    return "age1" + "".join(_CHARSET[d] for d in data + checksum)


def from_age_recipient(text: str) -> bytes:
    text = text.strip().lower()
    if not text.startswith("age1"):
        raise BadRequest("not an age recipient")
    data = [_CHARSET.find(c) for c in text[4:]]
    if any(d < 0 for d in data) or _polymod(_hrp_expand("age") + data) != 1:
        raise BadRequest("invalid age recipient checksum")
    raw = _convertbits(data[:-6], 5, 8, False)
    if raw is None or len(raw) != 32:
        raise BadRequest("age recipient must hold a 32-byte X25519 key")
    return bytes(raw)


def parse_public_key(value: str) -> bytes:
    """Accept base64 raw X25519 (32 bytes) or an age1 recipient; return the raw key."""
    value = (value or "").strip()
    if value.lower().startswith("age1"):
        return from_age_recipient(value)
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BadRequest("public key must be base64 or age1...") from exc
    if len(raw) != 32:
        raise BadRequest("X25519 public key must be 32 bytes")
    if raw == bytes(32):
        raise BadRequest("all-zero public key is not allowed")
    return raw


def fingerprint(raw: bytes) -> str:
    """Short, human-comparable fingerprint: first 16 bytes of SHA-256, hex, in groups of 4."""
    h = hashlib.sha256(b"agora-workspace-key-v1" + raw).hexdigest()[:32]
    return ":".join(h[i:i + 4] for i in range(0, 32, 4))
