"""Photo uploads for posts: check the file, strip every piece of metadata (EXIF/GPS, camera serials, XMP, PNG text
chunks, comments), then hand the clean copy to the feed engine with its ALT text.

Stripping happens here, before anything leaves Agora, so a member's location or device never reaches the engine even
if the engine's own processing changes. Only still and animated images are accepted for now.
"""
from __future__ import annotations

import io
import warnings
from typing import Any

from PIL import Image, ImageOps

from agora.core.errors import BadRequest

MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 40_000_000  # refuse decompression bombs well below Pillow's own warning level
ALT_MAX = 1500
FORMATS = {"JPEG": ("image/jpeg", "jpg"), "PNG": ("image/png", "png"), "WEBP": ("image/webp", "webp"), "GIF": ("image/gif", "gif")}


def clean_image(data: bytes) -> tuple[bytes, str, str]:
    """Return (clean bytes, mime, extension). The type comes from the file's content, never its name or header."""
    if not data:
        raise BadRequest("the file is empty")
    if len(data) > MAX_BYTES:
        raise BadRequest("photos can be at most 8 MB")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data))
            fmt = img.format or ""
            if fmt not in FORMATS:
                raise BadRequest("only JPEG, PNG, WebP or GIF photos can be attached")
            if img.width * img.height > MAX_PIXELS:
                raise BadRequest("that photo is too large")
            img.load()
    except BadRequest:
        raise
    except Exception as exc:
        raise BadRequest("that file is not a photo Agora can read") from exc
    mime, ext = FORMATS[fmt]
    out = io.BytesIO()
    if fmt == "GIF" and getattr(img, "is_animated", False):
        frames = []
        for i in range(img.n_frames):
            img.seek(i)
            frames.append(_pixels_only(img.convert("RGBA")))
        # Only pixels and timing are kept: comments and application extensions are gone.
        frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], loop=0,
                       duration=img.info.get("duration", 100), disposal=2)
    else:
        upright = ImageOps.exif_transpose(img)  # keep the photo upright, then drop the EXIF that said how
        clean = _pixels_only(upright.convert("RGB") if fmt == "JPEG" else upright)
        if fmt == "JPEG":
            clean.save(out, "JPEG", quality=90, optimize=True)
        elif fmt == "WEBP":
            clean.save(out, "WEBP", quality=90)
        else:
            clean.save(out, fmt)
    return out.getvalue(), mime, ext


def _pixels_only(img: Image.Image) -> Image.Image:
    """A brand-new image built from the pixels alone, so no metadata (EXIF, GPS, XMP, ICC, comments, PNG text) can
    ride along: Pillow re-saves whatever sits in `img.info`, so copying the pixels is the only sure way."""
    if img.mode == "P":
        img = img.convert("RGBA")
    return Image.frombytes(img.mode, img.size, img.tobytes())


def check_alt(alt: str) -> str:
    alt = " ".join((alt or "").split())
    if not alt:
        raise BadRequest("describe the photo (ALT text) so people using screen readers can follow")
    if len(alt) > ALT_MAX:
        raise BadRequest(f"ALT text can be at most {ALT_MAX} characters")
    return alt


def upload(bridge: Any, account_id: str, data: bytes, alt: str) -> dict[str, Any]:
    alt = check_alt(alt)
    clean, mime, ext = clean_image(data)
    # A neutral file name: the member's own file name can hold their name, project or device.
    return bridge.upload_media(account_id, clean, f"photo.{ext}", mime, alt)
