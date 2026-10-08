"""Optional "lite" rendition of images, for the slow public tunnel.

Measured on 2026-09-29: the free Cloudflare tunnel tops out around 20 KB/s, so a
1.8 MB Instagram original needs ~90 seconds to reach a phone and a 12 MB video
needs ten minutes. `?lite=1` re-encodes *images* to a 1080px long edge, which is
still more than enough to read on a phone or to feed to a model.

Videos are deliberately never touched: re-encoding video in the request path
costs far more CPU than the bandwidth it would save. The mini program keeps
getting originals — it runs over LAN, where speed is not the problem.
"""

from __future__ import annotations

import io
import logging

from PIL import Image, UnidentifiedImageError
from PIL import ImageOps

logger = logging.getLogger("ins.image")

# Absurd input is refused before it is decoded: Pillow will happily allocate a
# huge bitmap for a small file that claims to be 50000x50000.
MAX_TRACKED_BYTES = 40 * 1024 * 1024
# Decoded pixels are the thing that actually costs RAM: a 308 KB PNG can claim
# 10000x10000 and ask for ~400 MB of buffer. Pillow's own bomb check only fires
# above 2x its limit, so the 89M-179M band slips through with a warning only.
MAX_DECODED_PIXELS = 40_000_000
# Below this the re-encode is not worth the CPU or the quality loss.
MIN_SAVING = 0.15
SUPPORTED_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF"}


def _is_animated(img) -> bool:
    """Is there a second frame? A stripped-down still would be a different picture.

    `n_frames` cannot be trusted right after `Image.open`: Pillow only counts GIF
    frames as it seeks through them, so the attribute still says 1 for a two-frame
    animation. Asking for frame 1 is the one test that works for every format, and
    it costs a header seek rather than a decode.
    """
    try:
        img.seek(1)
    except (EOFError, OSError, ValueError):
        return False
    return True


def shrink_image(
    data: bytes,
    *,
    max_edge: int,
    quality: int,
    source_len: int | None = None,
) -> bytes:
    """Return a smaller rendition, or the original bytes on any doubt.

    Compression is a nicety: nothing here may turn a viewable image into an error.
    """
    if source_len is None:
        source_len = len(data)
    if source_len > MAX_TRACKED_BYTES or max_edge < 16:
        return data
    try:
        with Image.open(io.BytesIO(data)) as img:
            if (img.format or "").upper() not in SUPPORTED_FORMATS:
                return data
            if img.size[0] * img.size[1] > MAX_DECODED_PIXELS:
                return data
            # A stripped-down still of an animated picture is a different picture;
            # that is corruption, not compression, so the animation goes out as-is.
            if _is_animated(img):
                return data
            img.load()
            if max(img.size) <= max_edge:
                return data

            # Flattening alpha onto black would ruin stickers and transparent
            # logos, so anything with transparency stays a PNG.
            has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
            working = ImageOps.exif_transpose(img)
            working = working.convert("RGBA" if has_alpha else "RGB")
            working.thumbnail((max_edge, max_edge), Image.LANCZOS)

            out = io.BytesIO()
            if has_alpha:
                working.save(out, format="PNG", optimize=True)
            else:
                working.save(out, format="JPEG", quality=quality, optimize=True, progressive=True)
            result = out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        # Never a 500: the caller gets the bytes Instagram gave us. The bomb error
        # is not an OSError, so without it a picture that merely claims to be huge
        # would break the "compression never fails" promise above.
        logger.warning("lite skipped: %s", type(exc).__name__)
        return data

    if has_alpha:
        return result if len(result) < source_len else data
    if len(result) < source_len * (1 - MIN_SAVING):
        return result
    return data


def content_type_of(data: bytes) -> str:
    """The real format of the bytes we are about to send, so headers can follow."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return ""
