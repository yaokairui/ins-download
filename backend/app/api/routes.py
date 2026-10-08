"""HTTP surface: parse a link, then stream the media back through our domain."""

from __future__ import annotations

import asyncio
import logging
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from ..config import Settings
from ..errors import ParseTimeoutError, ServiceBusyError
from ..models.dto import MediaItem, ParseRequest, ParseResponse
from ..services.media_proxy import fetch_media, media_filename, target_from_token
from ..services.rate_limit import enforce
from ..services.resolvers.base import ResolvedMedia
from ..services.resolvers.factory import RESOLVER_NAME
from ..utils.tokens import issue_token
from ..utils.urls import parse_instagram_url

logger = logging.getLogger("ins.api")
router = APIRouter()

# Only a plain "bytes=0-1023" or open-ended "bytes=500-" / "bytes=-200" request is
# forwarded upstream; anything fancier (multi-range, the meaningless "bytes=-")
# is dropped so the CDN sees a simple GET.
RANGE_RE = re.compile(r"^bytes=(?:\d+-\d*|-\d+)$")


def base_url(request: Request, settings: Settings) -> str:
    if settings.public_base_url:
        return settings.public_base_url
    scheme = request.url.scheme
    if settings.trust_proxy_headers:
        # Cloudflare/Nginx terminate TLS and forward plain http to us, so the
        # scheme uvicorn sees would otherwise leak http:// into the answers.
        forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if forwarded in ("http", "https"):
            scheme = forwarded
    return f"{scheme}://{request.url.netloc}"


async def resolve_with_timeout(resolver, url: str, timeout: int) -> ResolvedMedia:
    """parth-dl blocks on urllib, so it runs in a worker thread with a hard deadline."""
    try:
        return await asyncio.wait_for(run_in_threadpool(resolver.resolve, url), timeout)
    except asyncio.TimeoutError as exc:
        logger.warning("parse timeout url_kind=%s", resolver.name)
        raise ParseTimeoutError() from exc


@router.get("/healthz", tags=["ops"])
async def healthz(request: Request) -> dict:
    return {"ok": True, "resolver": request.app.state.resolver.name}


@router.post(
    "/api/instagram/parse",
    response_model=ParseResponse,
    responses={400: {"model": dict}, 429: {"model": dict}},
)
async def parse_link(
    payload: ParseRequest,
    request: Request,
    _rate: None = Depends(enforce("parse")),
) -> ParseResponse:
    settings: Settings = request.app.state.settings
    link = parse_instagram_url(payload.url, max_length=settings.max_input_url_length)

    # asyncio.wait_for cannot kill a thread already blocked inside parth-dl, so
    # the only way to stop one caller from eating every worker thread is to
    # refuse the overflow. No await between the check and the acquire, so the
    # check cannot go stale.
    slots: asyncio.Semaphore = request.app.state.parse_slots
    if slots.locked():
        raise ServiceBusyError(detail="parse slots saturated")
    async with slots:
        info = await resolve_with_timeout(request.app.state.resolver, link.canonical_url, settings.parse_timeout)
    origin = base_url(request, settings)

    items: list[MediaItem] = []
    for idx, item in enumerate(info.items):
        token = issue_token(
            {"u": item.source_url, "k": item.type, "s": info.shortcode, "i": idx},
            settings.secret_key,
            settings.token_ttl,
        )
        filename = media_filename(info.shortcode, idx, item.source_url, item.type)
        items.append(
            MediaItem(
                type=item.type,
                url=f"{origin}/media/{token}/{filename}",
                index=idx,
                width=item.width,
                height=item.height,
                duration=item.duration,
            )
        )

    logger.info(
        "parse ok resolver=%s shortcode=%s type=%s items=%s",
        RESOLVER_NAME, info.shortcode, info.type, len(items),
    )
    return ParseResponse(
        type=info.type,
        shortcode=info.shortcode,
        uploader=info.uploader,
        title=info.title,
        duration=info.duration,
        items=items,
    )


@router.get("/media/{token}/{name}", responses={200: {"content": {"application/octet-stream": {}}}})
async def get_media(
    token: str,
    request: Request,
    dl: bool = False,
    lite: bool = False,
    _rate: None = Depends(enforce("media")),
) -> StreamingResponse:
    """Serve one media object.

    The trailing ``{name}`` (e.g. ``ins_AB12_1.jpg``) exists only so WeChat can
    tell an image from a video by URL suffix. Everything authoritative — source
    URL, kind, and the download filename — comes from the signed token, so the
    caller cannot steer this endpoint by editing it.

    ``?dl=1`` switches the response to attachment so a mobile browser offers to
    save the file instead of displaying it. ``?lite=1`` re-encodes images to a
    smaller rendition — the phone web page uses it because the free tunnel only
    manages ~20 KB/s and originals take minutes.
    """
    settings: Settings = request.app.state.settings
    raw_range = request.headers.get("range")
    range_header = raw_range if raw_range and RANGE_RE.match(raw_range) else None
    target = target_from_token(token, settings, range_header, lite=lite)

    slot: asyncio.Semaphore = request.app.state.media_slots
    try:
        # A bounded wait, because "someone else is nearly done" and "nobody will
        # ever get a slot" are different situations, and only the second one is a
        # refusal. Without a deadline a caller just spins forever behind slots that
        # a phone abandoned mid-download.
        await asyncio.wait_for(slot.acquire(), settings.media_queue_wait)
    except TimeoutError:
        raise ServiceBusyError(detail="media slots saturated") from None

    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            slot.release()

    try:
        result = await fetch_media(target, settings, request.app.state.http)
    except BaseException:
        release()
        raise

    headers = result.headers
    # Compact, token-free line: when a phone shows a broken image this is the
    # only way to tell "the request never arrived" from "we served it fine".
    logger.info(
        "media ok kind=%s bytes=%s name=%s status=%s",
        target.media_type, sum(len(chunk) for chunk in result.chunks), target.filename, result.status,
    )
    if dl:
        headers = {**headers, "Content-Disposition": headers["Content-Disposition"].replace("inline;", "attachment;", 1)}

    async def send_body():
        try:
            for chunk in result.chunks:
                yield chunk
        finally:
            release()

    # The whole file is already buffered, so the slot has to stay held until the
    # last byte leaves: releasing it right after the fetch let N slow clients
    # buffer N files at once, i.e. unbounded memory. The hand-back also has to be
    # *guaranteed* when the phone hangs up halfway: a suspended generator's
    # `finally` only runs whenever the garbage collector gets to it, and two
    # abandoned downloads were measured holding both slots permanently.
    return StreamingResponse(
        send_body(),
        status_code=result.status,
        headers=headers,
        background=BackgroundTask(release),
    )
