"""Duplicate figure detection with perceptual hashes (Pillow + numpy). Local only."""
from __future__ import annotations

import io

import numpy as np
from PIL import Image, UnidentifiedImageError

MAX_PIXELS = 40_000_000
MATCH_BITS = 6  # Hamming distance (of 64) at or below which two images count as the same figure


class BadImage(ValueError):
    pass


def _dct_matrix(n: int) -> np.ndarray:
    k = np.arange(n)[:, None]
    m = np.cos(np.pi * (2 * np.arange(n)[None, :] + 1) * k / (2 * n)) * np.sqrt(2 / n)
    m[0] /= np.sqrt(2)
    return m


_D = _dct_matrix(32)


def load(data: bytes) -> Image.Image:
    try:
        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        im = Image.open(io.BytesIO(data))
        im.load()
        return im
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise BadImage("not a readable image") from e


def phash(im: Image.Image) -> str:
    """64-bit DCT perceptual hash as 16 hex chars: robust to rescaling, recompression and mild edits."""
    g = np.asarray(im.convert("L").resize((32, 32), Image.Resampling.LANCZOS), dtype=np.float64)
    low = (_D @ g @ _D.T)[:8, :8]
    bits = (low > np.median(low.flatten()[1:])).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):016x}"


def distance(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def describe(data: bytes) -> dict[str, object]:
    im = load(data)
    return {"phash": phash(im), "width": im.width, "height": im.height}


def find_matches(ph: str, known: list[tuple[str, str]]) -> list[tuple[str, int]]:
    """known: (label, phash) pairs. Returns (label, distance) for near duplicates, closest first."""
    hits = [(label, distance(ph, h)) for label, h in known]
    return sorted((x for x in hits if x[1] <= MATCH_BITS), key=lambda x: x[1])
