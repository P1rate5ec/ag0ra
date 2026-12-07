"""Shamir secret sharing over GF(256): a small reference implementation.

Intended to run CLIENT-SIDE (in the app or on a member's machine): the group's recovery secret is split
into n shares so that any k of them rebuild it. Agora's server never sees the secret or the shares; this
Python version exists so the algorithm is tested and documented, and to generate test vectors for the
web and mobile ports. Field: GF(2^8) with the AES polynomial x^8 + x^4 + x^3 + x + 1 (0x11b).
Shares are (x, bytes) with x in 1..255; each byte of the secret uses its own random polynomial.
"""
from __future__ import annotations

import secrets


def _build_tables() -> tuple[list[int], list[int]]:
    exp = [0] * 512
    log = [0] * 256
    x = 1
    for i in range(255):
        exp[i] = x
        log[x] = i
        # multiply by the generator 3 (x + 1)
        x ^= (x << 1) ^ (0x11B if x & 0x80 else 0)
        x &= 0xFF
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_EXP, _LOG = _build_tables()


def gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def gf_div(a: int, b: int) -> int:
    if b == 0:
        raise ZeroDivisionError("division by zero in GF(256)")
    if a == 0:
        return 0
    return _EXP[(_LOG[a] - _LOG[b]) % 255]


def _eval_poly(coeffs: list[int], x: int) -> int:
    result = 0
    for c in reversed(coeffs):  # Horner
        result = gf_mul(result, x) ^ c
    return result


def split(secret: bytes, k: int, n: int) -> list[tuple[int, bytes]]:
    """Split `secret` into `n` shares, any `k` of which recover it."""
    if not secret:
        raise ValueError("secret must not be empty")
    if not (1 <= k <= n <= 255):
        raise ValueError("need 1 <= k <= n <= 255")
    shares: list[bytearray] = [bytearray() for _ in range(n)]
    for byte in secret:
        coeffs = [byte] + [secrets.randbelow(256) for _ in range(k - 1)]
        for i in range(n):
            shares[i].append(_eval_poly(coeffs, i + 1))
    return [(i + 1, bytes(s)) for i, s in enumerate(shares)]


def combine(shares: list[tuple[int, bytes]]) -> bytes:
    """Rebuild the secret from at least k distinct shares (Lagrange interpolation at x = 0).

    With fewer than k shares the output is unrelated random-looking bytes; Shamir cannot detect that,
    so callers should check the result against a stored fingerprint of the secret.
    """
    if not shares:
        raise ValueError("no shares")
    xs = [x for x, _ in shares]
    if len(set(xs)) != len(xs) or any(not (1 <= x <= 255) for x in xs):
        raise ValueError("share x values must be distinct and in 1..255")
    length = len(shares[0][1])
    if any(len(s) != length for _, s in shares):
        raise ValueError("shares have different lengths")
    out = bytearray()
    for pos in range(length):
        acc = 0
        for j, (xj, yj) in enumerate(shares):
            num, den = 1, 1
            for m, (xm, _) in enumerate(shares):
                if m != j:
                    num = gf_mul(num, xm)
                    den = gf_mul(den, xm ^ xj)
            acc ^= gf_mul(yj[pos], gf_div(num, den))
        out.append(acc)
    return bytes(out)


def encode_share(share: tuple[int, bytes]) -> str:
    """Printable form: `<x>-<hex>` (easy to copy into a password manager)."""
    x, data = share
    return f"{x}-{data.hex()}"


def decode_share(text: str) -> tuple[int, bytes]:
    x, _, hexdata = text.strip().partition("-")
    return int(x), bytes.fromhex(hexdata)
