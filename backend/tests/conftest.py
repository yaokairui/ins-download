"""Shared fixtures: the whole test suite runs offline against stub resolvers."""

from __future__ import annotations

import os

import httpx
from fastapi.testclient import TestClient

os.environ.setdefault("SECRET_KEY", "unit-test-secret-key-0123456789-abcdefgh")

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.resolvers.base import InstagramResolver, ResolvedItem, ResolvedMedia  # noqa: E402

CDN_IMAGE = "https://scontent-lga3-1.cdninstagram.com/v/t51.1/a.jpg?stp=all"
CDN_VIDEO = "https://scontent-lga3-1.cdninstagram.com/o1/v/t2/f2/m86/b.mp4?oh=abc"

JPEG = b"\xff\xd8\xff\xe0" + b"golden hour" * 8 + b"\xff\xd9"
# A "ftyp" box near the start is all the media sniffing check looks for.
MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"moovdata" * 8


def make_settings(**overrides) -> Settings:
    base = dict(
        secret_key="unit-test-secret-key-0123456789-abcdefgh",
        public_base_url="https://ins.example.test",
        parse_timeout=5,
        media_connect_timeout=2.0,
        media_read_timeout=2.0,
        media_total_timeout=5,
        max_media_bytes=1024 * 1024,
        token_ttl=600,
        rate_limit_enabled=False,
        parse_limit_per_min=100,
        media_limit_per_min=100,
        max_input_url_length=2000,
        media_max_concurrent=4,
        media_queue_wait=20,
        parse_max_concurrent=2,
        parse_limit_total_per_min=30,
        max_parse_body_bytes=8192,
        image_lite_enabled=True,
        image_lite_max_edge=1080,
        image_lite_quality=82,
        cors_origins=(),
        trust_proxy_headers=False,
        debug=False,
    )
    base.update(overrides)
    return Settings(**base)


class StubResolver(InstagramResolver):
    """Stands in for ParthDlResolver so the API can be tested without Instagram."""

    name = "stub"

    def __init__(self, media: ResolvedMedia | None = None, error: Exception | None = None):
        self.media = media
        self.error = error
        self.calls: list[str] = []

    def resolve(self, url: str) -> ResolvedMedia:
        self.calls.append(url)
        if self.error:
            raise self.error
        assert self.media is not None
        return self.media


def resolved_media(*kinds: str, shortcode: str = "AbC123def") -> ResolvedMedia:
    """Build what the resolver returns, preserving Instagram's own item order."""
    if not kinds:
        kinds = ("image",)
    items = [
        ResolvedItem(
            type=kind,
            source_url=CDN_VIDEO if kind == "video" else CDN_IMAGE,
            index=index,
            width=640,
            height=1136,
            duration=12.5 if kind == "video" else None,
        )
        for index, kind in enumerate(kinds)
    ]
    return ResolvedMedia(
        shortcode=shortcode,
        type="carousel" if len(kinds) > 1 else kinds[0],
        items=items,
        uploader="nasa",
        title="One post",
        duration=12.5 if "video" in kinds else None,
    )


def mock_transport(handler) -> httpx.MockTransport:
    """MockTransport that hands back streamable responses.

    A Response built with ``content=`` is already marked as read, which would
    make the proxy's ``aiter_raw()`` raise StreamConsumed. Real transports never
    do that, so rebuild the response as a byte stream here.
    """

    def wrapped(request: httpx.Request) -> httpx.Response:
        response = handler(request)
        try:
            body = response.content
        except httpx.ResponseNotRead:
            return response
        headers = dict(response.headers)
        headers.setdefault("content-length", str(len(body)))
        return httpx.Response(response.status_code, headers=headers, stream=httpx.ByteStream(body))

    return httpx.MockTransport(wrapped)


def make_client(
    resolver: InstagramResolver | None = None,
    transport: httpx.BaseTransport | None = None,
    raise_server_exceptions: bool = True,
    **settings_overrides,
) -> TestClient:
    """A TestClient whose upstream media traffic goes to ``transport``."""
    app = create_app(
        make_settings(**settings_overrides),
        resolver=resolver or StubResolver(resolved_media("image")),
        http_transport=transport,
    )
    return TestClient(app, raise_server_exceptions=raise_server_exceptions)
