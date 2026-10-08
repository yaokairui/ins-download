"""Safe media proxy: Instagram CDN bytes re-served from our own domain.

Why this exists: the mini program must never be handed an Instagram CDN URL.
Those URLs are ~2KB long, signed, short lived, and passing them through would
force us to allowlist Meta's domains in the WeChat console *and* turn the
download endpoint into an open URL fetcher.

So a token carries the source URL under an HMAC signature, and every fetch
re-validates the URL (and every redirect hop) against a fixed set of CDN hosts.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx
from starlette.concurrency import run_in_threadpool

from ..config import Settings
from ..errors import (
    MediaFetchError,
    MediaTooLargeError,
    RateLimitedError,
    TokenError,
    UnsafeMediaError,
    UnsupportedMediaTypeError,
)
from ..utils.tokens import verify_token
from .image_lite import MAX_TRACKED_BYTES, content_type_of, shrink_image
from .resolvers.parthdl import extension_for

# Instagram only ever serves media from these registered domains.
ALLOWED_MEDIA_HOSTS = ("cdninstagram.com", "fbcdn.net", "instagram.com")

CONTENT_TYPES = {
    "image": {"image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif"},
    "video": {"video/mp4", "video/mpeg4", "video/quicktime", "video/webm", "video/x-matroska"},
}

REDIRECT_STATUSES = {301, 302, 303, 307, 308}
MAX_REDIRECTS = 3
_IP_HOST_RE = re.compile(r"^(?:[\d.]+|[0-9A-Fa-f:]+)$")
# Anything outside a DNS hostname (backslashes, NULs, spaces, U+200B, ...) must
# never reach the HTTP client, even when it happens to end in an allowed suffix.
_HOST_SAFE_RE = re.compile(r"^[a-z0-9._-]+$")
_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._-]")
FILENAME_MAX = 80


def _looks_like_image(head: bytes) -> bool:
    return (
        head[:3] == b"\xff\xd8\xff"            # jpeg
        or head[:8] == b"\x89PNG\r\n\x1a\n"    # png, whole 8-byte signature
        or head[:6] in (b"GIF87a", b"GIF89a")
        or (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
    )


def _looks_like_video(head: bytes) -> bool:
    return (
        head[:4] == b"\x1a\x45\xdf\xa3"        # webm / matroska
        or head[:4] == b"OggS"
        or head[4:8] in (b"ftyp", b"styp", b"moov", b"mdat")  # iso-bmff family
    )


@dataclass(frozen=True)
class MediaTarget:
    url: str
    media_type: str
    filename: str
    range_header: str | None = None
    lite: bool = False


@dataclass(frozen=True)
class MediaResult:
    """Fetched media, kept as the chunks it arrived in.

    Deliberately not one ``bytes``: joining doubles peak memory for every
    in-flight download, and the response only ever needs to forward them.
    """

    chunks: list[bytes]
    status: int
    headers: dict[str, str]

    @property
    def body(self) -> bytes:
        return b"".join(self.chunks)


def head_of(chunks: list[bytes], size: int = 64) -> bytes:
    out = bytearray()
    for chunk in chunks:
        out.extend(chunk)
        if len(out) >= size:
            break
    return bytes(out[:size])


def host_allowed(host: str) -> bool:
    host = host.lower()
    if host.endswith("."):
        host = host[:-1]  # one trailing dot is DNS noise; more than one is not
    if not host or ".." in host or not _HOST_SAFE_RE.match(host) or _IP_HOST_RE.match(host):
        return False
    # Exact domain or a real subdomain — never "cdninstagram.com.attacker.test".
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in ALLOWED_MEDIA_HOSTS)


def validate_media_source(url: str) -> str:
    """Return the URL unchanged when it is safe to fetch, else raise UnsafeMediaError."""
    if not url or not isinstance(url, str) or len(url) > 4096:
        raise UnsafeMediaError()
    if any(char.isspace() or ord(char) < 0x20 for char in url):
        raise UnsafeMediaError()
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise UnsafeMediaError()
    try:
        port = parsed.port
    except ValueError:
        # A malformed port from an upstream Location is a refusal, not a 500.
        raise UnsafeMediaError()
    if parsed.username or parsed.password or port:
        raise UnsafeMediaError()
    if not host_allowed(parsed.hostname or ""):
        raise UnsafeMediaError()
    return url


def safe_filename(name: str) -> str:
    cleaned = _FILENAME_SAFE.sub("_", name or "media")
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    return cleaned.strip(".")[:80] or "media"


def media_filename(shortcode: str, index: int, source_url: str, media_type: str) -> str:
    """Download name, e.g. ``ins_DSvblF_1.jpg``.

    The extension is not cosmetic: WeChat's ``<image>`` and ``wx.downloadFile``
    infer the file type from the URL suffix, so a media URL ending in a bare
    token saves a file the iOS album API refuses to recognise.
    """
    ext = extension_for(source_url, media_type)
    # Trim the variable part *before* appending the extension. Trimming the
    # whole name afterwards used to cut the suffix off a long shortcode, which
    # silently reintroduces the type-inference bug the suffix exists to fix.
    stem = safe_filename(f"ins_{shortcode or 'ins'}_{index + 1}")
    return safe_filename(f"{stem[: FILENAME_MAX - len(ext)]}{ext}")


def target_from_token(
    token: str, settings: Settings, range_header: str | None = None, lite: bool = False
) -> MediaTarget:
    """Unwrap a media token. The stored URL is re-validated here, not just at issue time."""
    payload = verify_token(token, settings.secret_key)
    source = validate_media_source(str(payload.get("u") or ""))
    media_type = payload.get("k") if payload.get("k") in ("image", "video") else "video"
    index = payload.get("i")
    index = index if isinstance(index, int) and 0 <= index < 100 else 0
    filename = media_filename(str(payload.get("s") or "ins"), index, source, media_type)
    if lite and settings.image_lite_enabled and media_type == "image":
        # A lite answer is a different document from the bytes upstream, so it has
        # no valid byte ranges: forwarding Range here would serve the *original*
        # under a URL the client asked to have shrunk, and the response would go on
        # advertising Accept-Ranges for a file that no longer matches its own size.
        range_header = None
    return MediaTarget(
        url=source,
        media_type=media_type,
        filename=filename,
        range_header=range_header,
        lite=lite and settings.image_lite_enabled,
    )


def upstream_headers(range_header: str | None) -> dict[str, str]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
        ),
        # Ask for JPEG/MP4 explicitly: WeChat's album savers are happiest with
        # those, and Instagram will happily serve WebP if we let it.
        "Accept": "image/jpeg,image/png;q=0.9,video/mp4;q=0.9,*/*;q=0.5",
        # aiter_raw() hands back the *undecoded* body, so a gzipped answer would
        # fail the magic check below and turn a good file into a 415.
        "Accept-Encoding": "identity",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.instagram.com/",
    }
    if range_header:
        headers["Range"] = range_header
    return headers


def _status_to_error(status: int) -> Exception:
    if status in (401, 403, 404, 410):
        # The signed CDN URL expired between parse and save.
        return TokenError(detail=f"upstream {status}")
    if status == 429:
        return RateLimitedError(detail=f"upstream {status}")
    return MediaFetchError(detail=f"upstream {status}")


def _content_type_ok(media_type: str, content_type: str) -> bool:
    return content_type.split(";")[0].strip().lower() in CONTENT_TYPES[media_type]


def _magic_ok(head: bytes, media_type: str) -> bool:
    # Position-aware on purpose: an earlier "any of these bytes appear in the
    # first 12" test accepted b'{"BM":true}' as a PNG and b"<html ftypzzz" as MP4.
    return _looks_like_image(head) if media_type == "image" else _looks_like_video(head)


async def read_response(response: httpx.Response, max_bytes: int) -> list[bytes]:
    """Drain a streamed response into chunks, refusing to exceed the size cap."""
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise MediaTooLargeError(detail=f"declared {declared} bytes")
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_raw():
        total += len(chunk)
        if total > max_bytes:
            raise MediaTooLargeError(detail=f"streamed {total} bytes")
        if chunk:
            chunks.append(chunk)
    return chunks


async def fetch_media(target: MediaTarget, settings: Settings, client: httpx.AsyncClient) -> MediaResult:
    """Fetch one media object, retrying once when the connection itself fails.

    Instagram hands out signed URLs pointing at whichever CDN edge it likes, and
    a single edge can be unreachable from a given network while its neighbours
    work fine. One retry covers the transient case; a persistently unreachable
    edge still surfaces as a clean 502.

    The whole attempt is bounded by a real wall clock: httpx's own total timeout
    only applies to writing and connection pooling, so an edge that dribbles one
    byte every 29 seconds would otherwise pin a slot forever.
    """
    last_error: Exception | None = None
    try:
        async with asyncio.timeout(settings.media_total_timeout):
            for _ in range(2):
                try:
                    return await _fetch_once(target, settings, client)
                except httpx.TimeoutException as exc:
                    # A stall does not fix itself on the second attempt, and
                    # retrying doubles the time a download slot is held.
                    last_error = exc
                    break
                except httpx.TransportError as exc:
                    last_error = exc
    except TimeoutError as exc:
        raise MediaFetchError(detail=f"total timeout {settings.media_total_timeout}s") from exc
    raise MediaFetchError(detail=f"transport error: {type(last_error).__name__}: {last_error}")


async def _fetch_once(target: MediaTarget, settings: Settings, client: httpx.AsyncClient) -> MediaResult:
    """Fetch one media object, following at most MAX_REDIRECTS validated hops."""
    url = validate_media_source(target.url)
    headers = upstream_headers(target.range_header)

    for _ in range(MAX_REDIRECTS + 1):
        request = client.build_request("GET", url, headers=headers)
        response = await client.send(request, stream=True)
        if response.status_code not in REDIRECT_STATUSES:
            break
        location = response.headers.get("location")
        await response.aclose()
        if not location:
            raise MediaFetchError(detail="redirect without location")
        # Each hop comes from the upstream server, so each hop is re-validated.
        url = validate_media_source(urljoin(url, location))
    else:
        raise UnsafeMediaError(detail="too many redirects")

    try:
        if response.status_code >= 400:
            raise _status_to_error(response.status_code)
        chunks = await read_response(response, settings.max_media_bytes)
        status = response.status_code
        content_type = response.headers.get("content-type", "")
        content_range = response.headers.get("content-range", "")
    finally:
        await response.aclose()

    total = sum(len(chunk) for chunk in chunks)
    if not total:
        raise MediaFetchError(detail="empty body")
    if status == 206 and not target.range_header:
        raise MediaFetchError(detail="unexpected partial response")
    if not _content_type_ok(target.media_type, content_type):
        raise UnsupportedMediaTypeError(detail=f"content-type={content_type!r}")
    # A range window can be far too short to carry a signature (iPhone Safari
    # asks for bytes=0-1 while scrubbing video), so only full bodies are sniffed.
    if status != 206 and not _magic_ok(head_of(chunks), target.media_type):
        raise UnsupportedMediaTypeError(detail=f"magic mismatch for {target.media_type}")
    if status != 206:
        content_range = ""

    body_type = content_type.split(";")[0].strip() or (
        "image/jpeg" if target.media_type == "image" else "video/mp4"
    )
    filename = target.filename

    if target.lite and target.media_type == "image" and status != 206 and total <= MAX_TRACKED_BYTES:
        # Decoding and re-encoding are pure CPU. On the event loop that would stop
        # every other request mid-byte, so it goes to a worker thread; the media
        # slots already cap how many of those can run at once.
        shrunk = await run_in_threadpool(
            shrink_image,
            b"".join(chunks),
            max_edge=settings.image_lite_max_edge,
            quality=settings.image_lite_quality,
            source_len=total,
        )
        new_type = content_type_of(shrunk)
        if len(shrunk) < total and new_type:
            chunks = [shrunk]
            total = len(shrunk)
            body_type = new_type
            # The suffix is how WeChat and the Files app pick a handler, so it
            # has to describe the bytes we are actually sending.
            filename = re.sub(r"\.(jpe?g|png|webp|gif|bmp|tiff)$",
                              ".jpg" if new_type == "image/jpeg" else ".png",
                              filename, flags=re.IGNORECASE)

    out_headers = {
        "Content-Type": body_type,
        "Content-Length": str(total),
        "Content-Disposition": f'inline; filename="{filename}"',
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=300",
    }
    if status == 206 and content_range:
        out_headers["Content-Range"] = content_range
    return MediaResult(chunks=chunks, status=status, headers=out_headers)
