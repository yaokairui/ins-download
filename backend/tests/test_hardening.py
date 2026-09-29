"""Adversarial-review regressions (see docs/superpowers/plans/2026-09-29-adversarial-hardening.md).

Every test here reproduces a concrete attack or a real misbehaviour found while
reviewing the service as if it were already exposed on the public internet.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config
from app.config import get_settings
from app.errors import UnsafeMediaError
from app.main import create_app
from app.services.media_proxy import media_filename, validate_media_source
from app.services.rate_limit import InMemoryRateLimiter
from app.services.resolvers.base import InstagramResolver, ResolvedMedia
from tests.conftest import (
    CDN_IMAGE,
    JPEG,
    StubResolver,
    make_settings,
    mock_transport,
    resolved_media,
)


def _one_item_resolver() -> StubResolver:
    return StubResolver(resolved_media("image"))


# ---------------------------------------------------------------------------
# F1 — .env was never read, so a public service signed tokens with the dev key
# ---------------------------------------------------------------------------
def test_dotenv_default_path_is_the_backend_env_file():
    # parents[2] pointed at the repo root, where no .env exists. The real file
    # has always lived next to the `app` package, i.e. in backend/.
    assert config.DEFAULT_ENV_PATH.parent.name == "backend"
    assert config.DEFAULT_ENV_PATH == Path(config.__file__).resolve().parents[1] / ".env"


def test_load_dotenv_fills_env_but_never_overrides(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("HARDENING_TEST_KEY=from-file\n# comment\n\n", encoding="utf-8")
    monkeypatch.delenv("HARDENING_TEST_KEY", raising=False)
    config.load_dotenv(tmp_path / ".env")
    assert os.environ["HARDENING_TEST_KEY"] == "from-file"

    monkeypatch.setenv("HARDENING_TEST_KEY", "real-env-wins")
    config.load_dotenv(tmp_path / ".env")
    assert os.environ["HARDENING_TEST_KEY"] == "real-env-wins"


def test_startup_refuses_the_source_shipped_dev_secret():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(make_settings(secret_key="dev-only-insecure-secret"), resolver=_one_item_resolver())


def test_dev_secret_is_allowed_when_debug_is_on():
    create_app(
        make_settings(secret_key="dev-only-insecure-secret", debug=True),
        resolver=_one_item_resolver(),
    )


def test_short_secrets_are_refused():
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(make_settings(secret_key="abc"), resolver=_one_item_resolver())


# ---------------------------------------------------------------------------
# F2 — rate limiter: spoofable key, fail-open on 0, unbounded key count
# ---------------------------------------------------------------------------
def _make_limited_client(**overrides) -> TestClient:
    settings = make_settings(rate_limit_enabled=True, parse_limit_per_min=1, **overrides)
    return TestClient(create_app(settings, resolver=_one_item_resolver()))


def test_spoofed_leftmost_xff_cannot_bypass_the_limit():
    client = _make_limited_client(trust_proxy_headers=True)
    codes = [
        client.post(
            "/api/instagram/parse",
            json={"url": "https://www.instagram.com/p/AbC123def/"},
            headers={"x-forwarded-for": f"1.2.3.{i}", "cf-connecting-ip": "203.0.113.7"},
        ).status_code
        for i in range(2)
    ]
    assert codes == [200, 429]


def test_cloudflare_connecting_ip_is_preferred_even_without_the_trust_flag():
    client = _make_limited_client(trust_proxy_headers=False)
    url = "https://www.instagram.com/p/AbC123def/"
    same = [
        client.post("/api/instagram/parse", json={"url": url},
                    headers={"cf-connecting-ip": "203.0.113.7"}).status_code
        for _ in range(2)
    ]
    assert same == [200, 429]
    other = client.post("/api/instagram/parse", json={"url": url},
                        headers={"cf-connecting-ip": "198.51.100.4"}).status_code
    assert other == 200


def test_a_zero_limit_blocks_instead_of_failing_open():
    assert InMemoryRateLimiter().allow("parse:1.2.3.4", limit=0) is False


def test_key_count_is_a_hard_cap():
    limiter = InMemoryRateLimiter(max_keys=100)
    for i in range(5000):
        limiter.allow(f"parse:10.0.{i // 256}.{i % 256}", limit=1000)
    assert len(limiter._hits) <= 100


# ---------------------------------------------------------------------------
# F4 — unbounded parse fan-out starves the shared worker threads
# ---------------------------------------------------------------------------
class _BlockingResolver(InstagramResolver):
    name = "blocking"

    def __init__(self) -> None:
        self.calls = 0
        self.inside = threading.Event()
        self.release = threading.Event()

    def resolve(self, url: str) -> ResolvedMedia:  # runs on a worker thread
        self.calls += 1
        self.inside.set()
        self.release.wait(5)
        return resolved_media("image")


def test_saturated_parse_returns_503_without_touching_instagram():
    async def scenario() -> None:
        resolver = _BlockingResolver()
        app = create_app(make_settings(parse_max_concurrent=1), resolver=resolver)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                first = asyncio.create_task(
                    client.post("/api/instagram/parse", json={"url": "https://www.instagram.com/p/AbC123def/"})
                )
                await asyncio.to_thread(resolver.inside.wait, 5)
                second = await client.post(
                    "/api/instagram/parse", json={"url": "https://www.instagram.com/p/DeF456ghi/"}
                )
                assert second.status_code == 503
                assert resolver.calls == 1, "a rejected request must not reach Instagram"
                resolver.release.set()
                await first

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# F6 — request bodies were read in full before any size check
# ---------------------------------------------------------------------------
def test_oversized_parse_body_is_rejected_before_parsing():
    resolver = _one_item_resolver()
    client = TestClient(create_app(make_settings(), resolver=resolver))
    body = '{"url":"https://www.instagram.com/p/AbC123def/","junk":"' + "A" * 300_000 + '"}'
    response = client.post("/api/instagram/parse", content=body.encode(),
                           headers={"content-type": "application/json"})
    assert response.status_code == 413
    assert resolver.calls == []


def test_normal_parse_body_is_still_allowed():
    client = TestClient(create_app(make_settings(), resolver=_one_item_resolver()))
    assert client.post("/api/instagram/parse",
                       json={"url": "https://www.instagram.com/p/AbC123def/"}).status_code == 200


# ---------------------------------------------------------------------------
# F9 — truncation used to eat the file extension WeChat depends on
# ---------------------------------------------------------------------------
def test_long_shortcode_keeps_its_extension():
    name = media_filename("A" * 300, 1, CDN_IMAGE, "image")
    assert name.endswith(".jpg"), name
    assert len(name) <= 80


# ---------------------------------------------------------------------------
# F11 — a malformed upstream Location became a 500 instead of a clean refusal
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [
    "https://cdninstagram.com:abc/x.jpg",
    "https://cdninstagram.com:99999/x.jpg",
    "https://evil.test\\.cdninstagram.com/x.jpg",
    "https://cdninstagram.com../x.jpg",
])
def test_hostile_or_malformed_media_urls_are_refused(bad: str):
    with pytest.raises(UnsafeMediaError):
        validate_media_source(bad)


def test_ordinary_cdn_url_is_still_accepted():
    assert validate_media_source(CDN_IMAGE) == CDN_IMAGE


# ---------------------------------------------------------------------------
# F3 — buffered media outlived the concurrency slot, so memory was unbounded
# ---------------------------------------------------------------------------
def _media_app(**overrides):
    transport = mock_transport(lambda request: httpx.Response(
        200, content=JPEG * 40, headers={"content-type": "image/jpeg"}
    ))
    return create_app(make_settings(**overrides), resolver=_one_item_resolver(), http_transport=transport)


def _media_path(app) -> str:
    client = TestClient(app)
    with client:
        payload = client.post("/api/instagram/parse",
                              json={"url": "https://www.instagram.com/p/AbC123def/"}).json()
    url = payload["items"][0]["url"]
    return url[url.find("/media/"):]


def test_slot_is_held_until_the_last_byte_is_sent():
    """A slow client must not hand the next download the slot mid-send.

    httpx's ASGITransport buffers the whole body before returning, so it cannot
    observe the response while it is still streaming; the route is called
    directly and its body iterator is drained by hand instead.
    """
    async def scenario() -> None:
        from starlette.requests import Request

        from app.api.routes import get_media

        app = _media_app(media_max_concurrent=1)
        path = _media_path(app)
        token = path.split("/media/")[1].split("/")[0]
        slots = app.state.media_slots
        scope = {"type": "http", "app": app, "method": "GET", "path": path,
                 "headers": [], "query_string": b"", "scheme": "http", "root_path": ""}
        request = Request(scope)

        async with app.router.lifespan_context(app):
            assert slots._value == 1
            response = await get_media(token, request, dl=False, _rate=None)
            assert slots._value == 0, "fetching took the slot"
            sent = 0
            async for chunk in response.body_iterator:
                sent += len(chunk)
                assert slots._value == 0, "slot must stay held while bytes are still going out"
            assert sent > 0
            assert slots._value == 1, "the slot must come back once the body is done"

    asyncio.run(scenario())


def test_slot_is_released_when_the_fetch_fails():
    async def scenario() -> None:
        from starlette.requests import Request

        from app.api.routes import get_media

        def boom(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route to cdn", request=request)

        app = create_app(
            make_settings(media_max_concurrent=1),
            resolver=_one_item_resolver(),
            http_transport=mock_transport(boom),
        )
        path = _media_path(app)
        token = path.split("/media/")[1].split("/")[0]
        scope = {"type": "http", "app": app, "method": "GET", "path": path,
                 "headers": [], "query_string": b"", "scheme": "http", "root_path": ""}
        async with app.router.lifespan_context(app):
            with pytest.raises(Exception) as excinfo:
                await get_media(token, Request(scope), dl=False, _rate=None)
            assert excinfo.value.__class__.__name__ == "MediaFetchError"
            assert app.state.media_slots._value == 1, "a failed fetch must give the slot back"

    asyncio.run(scenario())


def test_media_body_is_not_copied_again_after_buffering():
    from app.services.media_proxy import MediaResult, read_response

    async def scenario() -> None:
        response = httpx.Response(
            200, headers={"content-type": "image/jpeg"}, stream=httpx.ByteStream(JPEG * 10)
        )
        chunks = await read_response(response, 1024 * 1024)
        assert isinstance(chunks, list) and chunks, "stream straight through, no second copy"
        assert b"".join(chunks) == JPEG * 10
        result = MediaResult(chunks=chunks, status=200, headers={})
        assert result.body == JPEG * 10

    asyncio.run(scenario())


def test_default_media_caps_keep_worst_case_memory_sane():
    settings = make_settings(media_max_concurrent=4, max_media_bytes=64 * 1024 * 1024)
    assert settings.media_max_concurrent * settings.max_media_bytes <= 512 * 1024 * 1024
    real = get_settings()
    assert real.media_max_concurrent * real.max_media_bytes <= 512 * 1024 * 1024, (
        "每个槽都对应一份整文件缓冲，两个默认值一起调大就会把内存吃掉"
    )


# ---------------------------------------------------------------------------
# F5 — media_total_timeout never bounded a request, and stalls were retried
# ---------------------------------------------------------------------------
class _StallingStream(httpx.AsyncByteStream):
    def __init__(self, chunks: int, delay: float) -> None:
        self.chunks, self.delay = chunks, delay
        self.served = 0

    async def __aiter__(self):
        for _ in range(self.chunks):
            await asyncio.sleep(self.delay)
            self.served += 1
            yield JPEG


def test_a_stalling_upstream_hits_a_wall_clock_deadline():
    async def scenario() -> None:
        stream = _StallingStream(chunks=200, delay=0.05)  # 10s of dribbles
        transport = httpx.MockTransport(lambda request: httpx.Response(
            200, headers={"content-type": "image/jpeg"}, stream=stream
        ))
        settings = make_settings(
            media_read_timeout=5, media_connect_timeout=5, media_total_timeout=1
        )
        app = create_app(settings, resolver=_one_item_resolver(), http_transport=transport)
        path = _media_path(app)
        started = time.monotonic()
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver",
                timeout=30.0,
            ) as client:
                response = await client.get(path)
        elapsed = time.monotonic() - started
        assert response.status_code == 502, response.status_code
        assert elapsed < 4, f"total deadline was not honoured ({elapsed:.1f}s)"
        assert app.state.media_slots._value == settings.media_max_concurrent

    asyncio.run(scenario())


def test_a_timeout_is_not_retried():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ReadTimeout("stalled", request=request)

    async def scenario() -> None:
        transport = httpx.MockTransport(handler)
        app = create_app(make_settings(), resolver=_one_item_resolver(), http_transport=transport)
        path = _media_path(app)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                assert (await client.get(path)).status_code == 502

    asyncio.run(scenario())
    assert len(calls) == 1, "a stalled read must not double the time a slot is held"
