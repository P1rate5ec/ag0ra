"""Text overlap by word shingling and MinHash. Pure functions, no I/O, no outside service."""
from __future__ import annotations

import hashlib
import re
import struct

SHINGLE = 5
PERMS = 128
_P = (1 << 61) - 1
_WORD = re.compile(r"[a-z0-9]+")


def _coeffs() -> list[tuple[int, int]]:
    out = []
    for i in range(PERMS):  # deterministic "random" coefficients so signatures are comparable across runs
        h = hashlib.sha256(f"agora-minhash-{i}".encode()).digest()
        a, b = struct.unpack(">QQ", h[:16])
        out.append((a % (_P - 1) + 1, b % _P))
    return out


_COEFFS = _coeffs()


def shingles(text: str, k: int = SHINGLE) -> set[int]:
    """Hashed word k-grams of the lower-cased alphanumeric words. Fewer than k words gives one shingle."""
    words = _WORD.findall(text.lower())
    if not words:
        return set()
    grams = [" ".join(words[i:i + k]) for i in range(max(1, len(words) - k + 1))]
    return {int.from_bytes(hashlib.blake2b(g.encode(), digest_size=8).digest(), "big") for g in grams}


def minhash(sh: set[int]) -> list[int]:
    if not sh:
        return [_P] * PERMS
    return [min((a * x + b) % _P for x in sh) for a, b in _COEFFS]


def jaccard_estimate(a: list[int], b: list[int]) -> float:
    return sum(1 for x, y in zip(a, b, strict=True) if x == y) / PERMS


def containment_estimate(jac: float, size_a: int, size_b: int) -> float:
    """Share of A's shingles that also occur in B, derived from the Jaccard estimate and the set sizes."""
    if size_a == 0 or jac <= 0:
        return 0.0
    inter = jac * (size_a + size_b) / (1 + jac)
    return min(1.0, inter / size_a)


def compare(text: str, other: str) -> dict[str, float]:
    a, b = shingles(text), shingles(other)
    j = jaccard_estimate(minhash(a), minhash(b))
    return {"jaccard": round(j, 3), "contained": round(containment_estimate(j, len(a), len(b)), 3)}
