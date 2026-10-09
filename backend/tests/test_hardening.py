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
def _make_limited_client(peer: str = "192.168.0.9", **overrides) -> TestClient:
    settings = make_settings(rate_limit_enabled=True, parse_limit_per_min=1, **overrides)
    return TestClient(create_app(settings, resolver=_one_item_resolver()), client=(peer, 50000))


def test_forwarded_headers_from_a_direct_connection_are_ignored():
    # A phone on the LAN needs no X-Forwarded-For; whatever it sends must not be
    # able to buy itself a fresh identity per request.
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


def test_cloudflare_connecting_ip_is_preferred_when_the_request_arrives_via_the_tunnel():
    client = _make_limited_client(peer="127.0.0.1", trust_proxy_headers=False)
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


def test_x_forwarded_for_never_buys_a_new_identity():
    # The leftmost hop is attacker text and the rightmost one is only as good as
    # the proxy that wrote it. This service has exactly one proxy in front of it
    # and that proxy writes cf-connecting-ip, so XFF is not consulted at all.
    for trust in (True, False):
        client = _make_limited_client(peer="127.0.0.1", trust_proxy_headers=trust)
        url = "https://www.instagram.com/p/AbC123def/"
        codes = [
            client.post("/api/instagram/parse", json={"url": url},
                        headers={"x-forwarded-for": f"1.2.3.{i}, 8.8.8.{i}"}).status_code
            for i in range(2)
        ]
        assert codes == [200, 429], f"trust_proxy_headers={trust} must not change the answer"


def test_loopback_with_no_trustworthy_identity_shares_one_bucket():
    client = _make_limited_client(peer="127.0.0.1", trust_proxy_headers=False)
    url = "https://www.instagram.com/p/AbC123def/"
    codes = [
        client.post("/api/instagram/parse", json={"url": url},
                    headers={"x-forwarded-for": f"7.7.{i}.1"}).status_code
        for i in range(2)
    ]
    assert codes == [200, 429]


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


def test_default_media_caps_keep_worst_case_memory_sane(monkeypatch):
    settings = make_settings(media_max_concurrent=4, max_media_bytes=64 * 1024 * 1024)
    assert settings.media_max_concurrent * settings.max_media_bytes <= 512 * 1024 * 1024
    # get_settings() reads the developer's shell and backend/.env, so without this
    # the "the shipped defaults are safe" claim quietly depended on the machine
    # running the tests: one exported MAX_MEDIA_BYTES made it fail for no real bug.
    monkeypatch.setattr(os, "environ", {})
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


# ---------------------------------------------------------------------------
# F8 — a shape change inside parth-dl became a 500 instead of a clean refusal
# ---------------------------------------------------------------------------
class _FakeDownloader:
    def __init__(self, info) -> None:
        self._info = info

    def get_info(self, url: str):
        return self._info


def _resolver_returning(info):
    from app.services.resolvers.parthdl import ParthDlResolver

    return ParthDlResolver(downloader_factory=lambda: _FakeDownloader(info))


def _image_info(width="1080", height="1350", duration="8.0"):
    return {
        "id": "AbC123def",
        "type": "image",
        "uploader": "nasa",
        "duration": duration,
        "entries": [
            {"kind": "image", "formats": [{"url": CDN_IMAGE, "width": width, "height": height}]}
        ],
    }


@pytest.mark.parametrize("broken", [
    {"id": "x", "type": "image", "entries": 5},
    {"id": "x", "type": "image", "entries": [{"kind": "image", "formats": "nope"}]},
    "not-a-dict",
    None,
])
def test_broken_resolver_shapes_raise_a_user_safe_error(broken):
    from app.errors import AppError

    with pytest.raises(AppError) as excinfo:
        _resolver_returning(broken).resolve("https://www.instagram.com/p/AbC123def/")
    assert excinfo.value.status < 500, "must not surface as a 500"


def test_numeric_strings_from_the_resolver_are_coerced():
    media = _resolver_returning(_image_info()).resolve("https://www.instagram.com/p/AbC123def/")
    assert media.items[0].width == 1080
    assert media.items[0].height == 1350
    assert media.duration == 8.0


def test_garbage_dimensions_become_none_instead_of_a_validation_error():
    media = _resolver_returning(_image_info(width=[1, 2], height={"a": 1})).resolve(
        "https://www.instagram.com/p/AbC123def/"
    )
    assert media.items[0].width is None
    assert media.items[0].height is None


def test_parse_endpoint_survives_string_dimensions():
    client = TestClient(
        create_app(make_settings(), resolver=_resolver_returning(_image_info()))
    )
    with client:
        response = client.post("/api/instagram/parse", json={"url": "https://www.instagram.com/p/AbC123def/"})
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["width"] == 1080


# ---------------------------------------------------------------------------
# F10 — the magic-byte test was a substring search, and short ranges 415'd
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("fake_image", [
    b'{"BM":true}xxxx',
    b"RIFF\x00\x00\x00\x00AVI ",
    b"<html><b>BM</b>",
    b"\x00\x00PNG\x00\x00",
])
def test_non_media_bytes_are_no_longer_accepted_as_images(fake_image: bytes):
    from app.services.media_proxy import _magic_ok

    assert _magic_ok(fake_image, "image") is False


@pytest.mark.parametrize("fake_video", [b"<html ftypzzzz", b"ftyp" + b"\x00" * 8])
def test_non_media_bytes_are_no_longer_accepted_as_videos(fake_video: bytes):
    from app.services.media_proxy import _magic_ok

    assert _magic_ok(fake_video, "video") is False


@pytest.mark.parametrize("real", [
    (b"\xff\xd8\xff\xe0JFIF", "image"),
    (b"\x89PNG\r\n\x1a\n\x00\x00", "image"),
    (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image"),
    (b"GIF89a\x00\x00", "image"),
    (b"\x00\x00\x00\x18ftypmp42", "video"),
    (b"\x00\x00\x00\x18stypiso6", "video"),
    (b"\x1a\x45\xdf\xa3\x01\x00", "video"),
])
def test_genuine_media_still_passes(real):
    from app.services.media_proxy import _magic_ok

    head, kind = real
    assert _magic_ok(head, kind) is True


def test_a_two_byte_range_window_is_served_instead_of_refused():
    """iPhone Safari probes bytes=0-1 while scrubbing; that must not 415.

    The mock upstream honours Range and really answers 206, because a transport
    that always said 200 made this assert a tautology: the partial-response
    branch it is meant to protect never ran.
    """
    async def scenario() -> None:
        from app.api.routes import get_media

        def serve_range(request: httpx.Request) -> httpx.Response:
            if request.headers.get("range") == "bytes=0-1":
                return httpx.Response(
                    206,
                    content=b"\xff\xd8",  # too short to carry a JPEG signature
                    headers={"content-type": "image/jpeg", "content-range": "bytes 0-1/1024"},
                )
            return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})

        transport = mock_transport(serve_range)
        app = create_app(make_settings(media_max_concurrent=4), resolver=_one_item_resolver(), http_transport=transport)
        path = _media_path(app)
        token = path.split("/media/")[1].split("/")[0]
        async with app.router.lifespan_context(app):
            response = await get_media(
                token, _request_scope(app, path, headers=[(b"range", b"bytes=0-1")]), dl=False, _rate=None
            )
        assert response.status_code == 206, "两个字节也要照常给，不能当成非法类型拒掉"
        assert response.headers["content-range"] == "bytes 0-1/1024"

    asyncio.run(scenario())


def test_a_full_body_that_is_not_really_media_is_still_refused():
    """跳过 206 的嗅探不能顺手把整文件也不嗅：只认前两字节的假 JPEG 必须 415。"""
    from app.services.media_proxy import _magic_ok

    assert _magic_ok(b"\xff\xd8", "image") is False
    assert _magic_ok(b'{"BM":true}xxxx', "image") is False


@pytest.mark.parametrize("value,accepted", [
    ("bytes=0-1", True),
    ("bytes=0-", True),
    ("bytes=-500", True),
    ("bytes=-", False),
    ("bytes=0-1,3-4", False),
    ("bytes=abc", False),
    ("bytes=0-1\r\n", False),
])
def test_range_parser_only_forwards_plain_windows(value: str, accepted: bool):
    from app.api.routes import RANGE_RE

    assert bool(RANGE_RE.match(value)) is accepted


# ---------------------------------------------------------------------------
# F12 — a gzipped answer would have been sniffed as "not media"
# ---------------------------------------------------------------------------
def test_upstream_is_asked_not_to_compress():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["accept-encoding"] = request.headers.get("accept-encoding")
        return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})

    app = create_app(make_settings(), resolver=_one_item_resolver(),
                     http_transport=mock_transport(handler))
    path = _media_path(app)
    with TestClient(app) as client:
        assert client.get(path).status_code == 200
    assert seen["accept-encoding"] == "identity"


# ---------------------------------------------------------------------------
# 手机网页版：微信内置浏览器的两个坑（缓存 + CSP）
# ---------------------------------------------------------------------------
def test_web_files_are_never_served_stale():
    # 微信/Safari 会缓存页面文件，改完之后手机上看到的还是旧行为。
    client = TestClient(create_app(make_settings(), resolver=_one_item_resolver()))
    with client:
        for path in ("/app/", "/app/app.js", "/app/style.css"):
            assert client.get(path).headers.get("cache-control") == "no-cache", path


def test_page_has_no_csp_meta_because_wechat_injects_its_own_scripts():
    # 页面级 CSP 的 script-src 会连微信自己注入的脚本一起拦掉，iOS 微信里
    # 表现为图片全是裂的。这里没有 innerHTML，图片地址也钉死在本域。
    client = TestClient(create_app(make_settings(), resolver=_one_item_resolver()))
    with client:
        html = client.get("/app/").text
    assert "Content-Security-Policy" not in html
    assert 'name="referrer"' in html


def test_images_are_not_lazy_loaded():
    # 懒加载在微信内置浏览器里不可靠：第一张明明在屏幕上也可能不触发。
    client = TestClient(create_app(make_settings(), resolver=_one_item_resolver()))
    with client:
        script = client.get("/app/app.js").text
    assert "loading = 'lazy'" not in script and "loading='lazy'" not in script
    assert "onerror" in script, "加载失败要在页面上说人话，而不是留一个裂开图标"


def test_web_page_still_uses_the_renditions_it_is_supposed_to():
    """网页版这三条只存在于 app.js 里，后端测试看不见就等于没有。"""
    client = TestClient(create_app(make_settings(), resolver=_one_item_resolver()))
    with client:
        script = client.get("/app/app.js").text
    assert "?lite=1" in script, "网页版图片必须走省流量档：隧道上一张原图要等一分多钟"
    assert "download.download =" not in script, (
        "文件名交给 Content-Disposition：省流量档实际是 JPEG 还是 PNG 只有后端知道，"
        "客户端自己起名会让后缀和真实字节对不上"
    )
    assert "failures.push" in script, "六张坏三张时不能只报最后那一张"
    assert "sessionStorage" in script, "点下载把页面顶掉之后，用户粘的链接不该没了"


# ---------------------------------------------------------------------------
# 2026-10-08 第二轮对抗性复查：G1–G6
# ---------------------------------------------------------------------------
def _request_scope(app, path: str, headers=None):
    from starlette.requests import Request

    scope = {
        "type": "http", "app": app, "method": "GET", "path": path,
        "headers": headers or [], "query_string": b"", "scheme": "http", "root_path": "",
    }
    return Request(scope)


def test_a_client_that_hangs_up_mid_download_gives_the_slot_back():
    """手机切后台、微信被杀掉：下载传到一半就断，通道必须还得回来。

    实测过：断连时挂起的生成器不会被立刻关闭，`finally` 里的 release 永远排不上，
    两次中断就把两个通道占死，之后所有人点保存都只是转圈，非重启不可。
    """
    async def scenario() -> None:
        import gc

        from app.api.routes import get_media

        app = _media_app(media_max_concurrent=1)
        path = _media_path(app)
        token = path.split("/media/")[1].split("/")[0]
        async with app.router.lifespan_context(app):
            response = await get_media(token, _request_scope(app, path), dl=False, lite=False, _rate=None)
            body = response.body_iterator
            await body.__anext__()  # 第一个字节已经出门，客户端此刻消失
            del body
            gc.collect()
            assert app.state.media_slots._value == 0, "生成器被丢在半路时 finally 并不可靠"
            assert response.background is not None, "断连路径必须由 background 兜底"
            await response.background()  # Starlette 在发送结束之后一定会执行它
            assert app.state.media_slots._value == 1, "断连之后通道必须回到可用"

    asyncio.run(scenario())


def test_two_abandoned_downloads_do_not_wedge_the_media_endpoint():
    async def scenario() -> None:
        import gc

        from app.api.routes import get_media

        app = _media_app(media_max_concurrent=1)
        path = _media_path(app)
        token = path.split("/media/")[1].split("/")[0]
        async with app.router.lifespan_context(app):
            first = await get_media(token, _request_scope(app, path), _rate=None)
            await first.body_iterator.__anext__()
            abandoned = first.body_iterator
            del abandoned
            gc.collect()
            await first.background()  # 客户端断开时 Starlette 做的事
            second = await get_media(token, _request_scope(app, path), _rate=None)
            assert app.state.media_slots._value == 0, "第二次下载要能拿到通道"
            async for _ in second.body_iterator:
                pass
            assert app.state.media_slots._value == 1

    asyncio.run(scenario())


def test_a_blocked_media_slot_becomes_a_clear_answer_not_an_endless_spinner():
    async def scenario() -> None:
        from app.api.routes import get_media
        from app.errors import ServiceBusyError

        app = _media_app(media_max_concurrent=1, media_queue_wait=0.2)
        path = _media_path(app)
        token = path.split("/media/")[1].split("/")[0]
        async with app.router.lifespan_context(app):
            await app.state.media_slots.acquire()
            with pytest.raises(ServiceBusyError):
                await get_media(token, _request_scope(app, path), _rate=None)
            assert app.state.media_slots._value == 0, "排队超时不能顺手占走一个通道"

    asyncio.run(scenario())


def test_lite_re_encode_does_not_freeze_the_event_loop(monkeypatch):
    """重编码是纯 CPU 活：压在事件循环上，压一张图的时间里别人一个字节都收不到。"""
    import app.services.media_proxy as mp

    calls: list[int] = []

    def slow_encode(data, **_kwargs):
        calls.append(len(data))
        time.sleep(0.25)  # 一张 1.8MB 原图在本机就是这个量级
        return data

    monkeypatch.setattr(mp, "shrink_image", slow_encode)

    async def scenario() -> None:
        app = _media_app()
        path = _media_path(app)
        token = path.split("/media/")[1].split("/")[0]
        target = mp.target_from_token(token, make_settings(), None, lite=True)
        gaps: list[float] = []
        stop = False

        async def ticker() -> None:
            last = time.perf_counter()
            while not stop:
                await asyncio.sleep(0.005)
                now = time.perf_counter()
                gaps.append(now - last)
                last = now

        task = asyncio.create_task(ticker())
        try:
            async with app.router.lifespan_context(app):
                await mp.fetch_media(target, make_settings(), app.state.http)
        finally:
            stop = True
            await task
        assert calls, "压缩压根没跑起来，这个测试就只是在骗自己"
        assert gaps and max(gaps) < 0.1, f"事件循环被压缩挡住了 {max(gaps):.2f}s"

    asyncio.run(scenario())


def test_a_chunked_parse_body_is_refused_before_it_is_buffered():
    """上限只看 Content-Length 的话，分块请求就绕过了它，而且是在限流之前整个读进内存。"""
    resolver = _one_item_resolver()
    client = TestClient(create_app(make_settings(), resolver=resolver), client=("192.168.0.9", 5000))

    def junk():
        block = b'{"url":"' + b"x" * 8192
        for _ in range(64):
            yield block

    with client:
        response = client.post("/api/instagram/parse", content=junk())
    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"
    assert resolver.calls == [], "没读完请求体之前不应该去打 Instagram"


def test_the_shared_parse_budget_protects_this_machines_ip():
    """Instagram 按本机这一个出口 IP 记账：访客各限各的，加起来照样能把主人封掉。"""
    settings = make_settings(rate_limit_enabled=True, parse_limit_per_min=100, parse_limit_total_per_min=3)
    client = TestClient(create_app(settings, resolver=_one_item_resolver()), client=("192.168.0.9", 50000))
    codes: list[int] = []
    with client:
        for i in range(5):
            response = client.post(
                "/api/instagram/parse",
                json={"url": "https://www.instagram.com/p/AbC123def/"},
                headers={"cf-connecting-ip": f"8.8.8.{i}"},
            )
            codes.append(response.status_code)
    assert codes[:3] == [200, 200, 200]
    assert codes[3:] == [429, 429]


def test_a_lite_image_is_never_served_in_byte_ranges():
    """压缩结果是另一份文件，切不得：切了就等于把原图当成省流量档发出去。"""
    from app.services.media_proxy import target_from_token
    from app.utils.tokens import issue_token

    settings = make_settings()
    token = issue_token({"u": CDN_IMAGE, "k": "image", "s": "AbC123def", "i": 0}, settings.secret_key, 600)
    lite = target_from_token(token, settings, "bytes=0-99", lite=True)
    assert lite.range_header is None, "带 lite 的图不能转发 Range"
    whole = target_from_token(token, settings, "bytes=0-99", lite=False)
    assert whole.range_header == "bytes=0-99", "视频还要拖动进度条，Range 得留着"


def test_media_errors_never_log_the_signed_token():
    """/media/{token}/{name} 里那段 token 解出来就是 Instagram 签名直链，日志不是放它的地方。"""
    from app.main import safe_log_path

    assert safe_log_path("/media/eyJ1aVwiOiIxMjM0NTY3ODkw/ins_AbC123_1.jpg") == "/media/ins_AbC123_1.jpg"
    assert safe_log_path("/api/instagram/parse") == "/api/instagram/parse"
    assert safe_log_path("/media/short") == "/media/short"


def test_the_launcher_bat_keeps_the_flag_and_the_encoding(tmp_path):
    """双击启动后端的那个 .bat：两个都必须守住的东西。

    1) `--no-proxy-headers` 少了它，uvicorn 会拿访客自己编的 X-Forwarded-For 当客户端
       地址，限流等于没有 —— 这条全靠命令行，代码里没有任何兜底。
    2) 文件必须是中文 Windows 的 GBK 编码。用编辑器另存成 UTF-8 之后，cmd 的批处理
       解析器会把一行拆成两半执行（实测报 "'件里，就用' is not recognized"），
       表面还能启动，提示文字和后面的命令却已经错了。
    """
    bat = Path(__file__).resolve().parents[1] / "启动后端.bat"
    assert bat.is_file(), "README 的重启清单指着这个文件，别删"
    text = bat.read_bytes().decode("gbk")
    assert "--no-proxy-headers" in text
    assert "--app-dir ." in text and "--host 0.0.0.0" in text
    assert "uvicorn.exe" in text
    with pytest.raises(UnicodeDecodeError):
        bat.read_bytes().decode("utf-8")  # 被另存成 UTF-8 的话，这条会红
    assert b"\r\n" in bat.read_bytes(), "批处理要 CRLF，LF 会让 goto/标签行为不稳"
