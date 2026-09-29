"""Adapter around the third-party ``parth-dl`` package (MIT licensed).

parth-dl is used through its documented package API only (``InstagramDownloader``
and ``get_info``); nothing here patches its internals. Its exception hierarchy is
translated into our own error codes so the API layer never sees library text.
"""

from __future__ import annotations

import posixpath
import re

from ...errors import (
    AppError,
    InvalidUrlError,
    ParseFailedError,
    ParseTimeoutError,
    PrivateContentError,
    UpstreamNetworkError,
)
from .base import InstagramResolver, ResolvedItem, ResolvedMedia

# No .heic here even though Instagram's CDN paths use it: the media proxy only
# accepts jpeg/png/gif/webp bytes, and WeChat chooses the album handler by the
# URL suffix, so a .heic name would send real JPEG bytes down the wrong path.
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".m4v"}

# Instagram's own wording. Deliberately narrow: parth-dl's catch-all failure
# message also contains the word "private", and guessing from that would tell a
# user their link is private when it is merely deleted.
_PRIVATE_HINTS = (
    "account is private",
    "private account",
    "posts are private",
    "only by approved followers",
    "account is restricted",
)


def extension_for(source_url: str, media_kind: str) -> str:
    """File extension for the album save: the CDN path wins, the kind is the fallback."""
    ext = posixpath.splitext(re.split(r"[?#]", source_url)[0])[1].lower()
    allowed = _IMAGE_EXTS if media_kind == "image" else _VIDEO_EXTS
    if ext in allowed:
        return ext
    return ".jpg" if media_kind == "image" else ".mp4"


def pick_best(formats: list[dict]) -> dict | None:
    usable = [f for f in formats if isinstance(f, dict) and f.get("url")]
    if not usable:
        return None
    return max(usable, key=lambda f: (f.get("width") or 0) * (f.get("height") or 0))


def normalize_info(info: dict) -> ResolvedMedia:
    """Flatten parth-dl's metadata into our resolver-agnostic shape.

    ``entries`` is already in Instagram's own carousel order, so the list order
    is preserved verbatim for mixed image+video posts.
    """
    kind = info.get("type") or "image"
    if kind not in ("image", "video", "carousel"):
        kind = "image"

    items: list[ResolvedItem] = []
    for entry in info.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        media_type = "video" if entry.get("kind") == "video" else "image"
        best = pick_best(entry.get("formats") or [])
        if not best:
            continue
        items.append(
            ResolvedItem(
                type=media_type,
                source_url=best["url"],
                index=len(items),
                width=best.get("width"),
                height=best.get("height"),
                duration=info.get("duration") if media_type == "video" else None,
            )
        )

    if not items:
        raise ParseFailedError()

    declared = info.get("type")
    if len(items) == 1 and declared == "carousel":
        kind = items[0].type
    elif len(items) > 1:
        kind = "carousel"
    else:
        kind = items[0].type

    title = (info.get("title") or "").strip()[:300] or None
    uploader = str(info.get("uploader") or "").strip() or None
    duration = info.get("duration")
    return ResolvedMedia(
        shortcode=str(info.get("id") or "unknown"),
        type=kind,  # type: ignore[arg-type]
        items=items,
        uploader=uploader,
        title=title,
        duration=duration if isinstance(duration, (int, float)) else None,
    )


class ParthDlResolver(InstagramResolver):
    name = "parth-dl"

    def __init__(self, downloader_factory=None):
        # Injectable for tests; production uses parth_dl.InstagramDownloader.
        if downloader_factory is None:
            from parth_dl import InstagramDownloader

            def downloader_factory():
                return InstagramDownloader(quiet=True, verbose=False)

        self._factory = downloader_factory

    def resolve(self, url: str) -> ResolvedMedia:
        from parth_dl import DownloadError, NetworkError, RateLimitError, ValidationError

        try:
            info = self._factory().get_info(url)
        except ValidationError as exc:
            raise InvalidUrlError(detail=str(exc)) from exc
        except RateLimitError as exc:
            # Instagram throttling is retriable and not the user's fault.
            raise ParseFailedError(detail=str(exc)) from exc
        except NetworkError as exc:
            raise _classify_network_error(exc) from exc
        except DownloadError as exc:
            raise _classify_download_error(exc) from exc
        except (InvalidUrlError, ParseFailedError):
            raise
        except Exception as exc:  # never surface a library traceback
            raise ParseFailedError(detail=str(exc)) from exc

        if not isinstance(info, dict):
            raise ParseFailedError()
        return normalize_info(info)


def _is_timeout(text: str) -> bool:
    return "timed out" in text or "timeout" in text


def _is_private_text(text: str) -> bool:
    return any(hint in text for hint in _PRIVATE_HINTS)


def _is_inaccessible(text: str) -> bool:
    # Instagram answers 401/404 for deleted, region-blocked and private content
    # alike, so none of those get diagnosed more precisely than "unavailable".
    return any(code in text for code in ("401", "403", "404", "410", "unauthorized", "not found"))


def _classify_network_error(exc: Exception) -> AppError:
    text = str(exc).lower()
    if _is_private_text(text):
        return PrivateContentError(detail=str(exc))
    if _is_timeout(text):
        return ParseTimeoutError(detail=str(exc))
    if _is_inaccessible(text):
        return ParseFailedError(detail=str(exc))
    return UpstreamNetworkError(detail=str(exc))


def _classify_download_error(exc: Exception) -> AppError:
    text = str(exc).lower()
    if _is_private_text(text):
        return PrivateContentError(detail=str(exc))
    if "unsupported url format" in text or "invalid instagram media url" in text:
        return InvalidUrlError(detail=str(exc))
    return ParseFailedError(detail=str(exc))
