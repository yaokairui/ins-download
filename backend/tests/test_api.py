"""End-to-end HTTP tests: parse -> proxy URL -> bytes, plus every error copy."""

from __future__ import annotations

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.errors import (
    ParseFailedError,
    PrivateContentError,
    RateLimitedError,
    UpstreamNetworkError,
)
from conftest import (
    CDN_IMAGE,
    JPEG,
    MP4,
    StubResolver,
    make_client,
    mock_transport,
    resolved_media,
)

GOOD_URL = "https://www.instagram.com/reel/AbC123defXY/"


def media_urls(payload: dict) -> list[str]:
    return [item["url"] for item in payload["items"]]


# --------------------------------------------------------------------------
# health & docs
# --------------------------------------------------------------------------

def test_healthz_reports_the_active_resolver():
    with make_client() as client:
        assert client.get("/healthz").json() == {"ok": True, "resolver": "stub"}


def test_openapi_is_not_published_by_default():
    with make_client() as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_openapi_is_available_in_debug_mode():
    with make_client(debug=True) as client:
        assert client.get("/docs").status_code == 200


# --------------------------------------------------------------------------
# parse
# --------------------------------------------------------------------------

def test_parse_single_image_returns_one_proxy_item():
    with make_client(StubResolver(resolved_media("image"))) as client:
        response = client.post("/api/instagram/parse", json={"url": GOOD_URL})
    assert response.status_code == 200
    body = response.json()
    assert body["type"] == "image"
    assert body["shortcode"] == "AbC123def"
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["type"] == "image"
    assert item["url"].startswith("https://ins.example.test/media/")
    assert item["width"] == 640


def test_parse_sends_the_canonical_link_to_the_resolver():
    resolver = StubResolver(resolved_media("image"))
    with make_client(resolver) as client:
        client.post("/api/instagram/parse", json={"url": "https://instagr.am/p/AbC123def/"})
    assert resolver.calls == ["https://www.instagram.com/p/AbC123def/"]


def test_mixed_carousel_keeps_order_and_types():
    with make_client(StubResolver(resolved_media("image", "video", "image", "video"))) as client:
        body = client.post("/api/instagram/parse", json={"url": GOOD_URL}).json()
    assert body["type"] == "carousel"
    assert [i["type"] for i in body["items"]] == ["image", "video", "image", "video"]
    assert [i["index"] for i in body["items"]] == [0, 1, 2, 3]
    assert len({i["url"] for i in body["items"]}) == 4


def test_no_instagram_cdn_url_reaches_the_mini_program():
    with make_client(StubResolver(resolved_media("image", "video"))) as client:
        raw = client.post("/api/instagram/parse", json={"url": GOOD_URL}).text
    assert "cdninstagram" not in raw
    assert "instagram.com" not in raw
    assert CDN_IMAGE not in raw


# --------------------------------------------------------------------------
# parse errors: each one is a copy check as much as a status check
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    "payload,code,message",
    [
        ({"url": "https://www.tiktok.com/@a/video/1"}, "invalid_url", "这好像不是有效的 Instagram 链接"),
        ({"url": ""}, "invalid_url", "这好像不是有效的 Instagram 链接"),
        ({"url": "https://www.instagram.com/stories/nasa/123/"}, "unsupported_story", "当前版本暂不支持 Story"),
        ({"url": "https://www.instagram.com/nasa/"}, "unsupported_content", "请复制具体的帖子或 Reels 链接，暂不支持主页链接"),
    ],
)
def test_parse_rejects_before_calling_instagram(payload, code, message):
    resolver = StubResolver(resolved_media("image"))
    with make_client(resolver) as client:
        response = client.post("/api/instagram/parse", json=payload)
    assert response.status_code == 400
    assert response.json() == {"code": code, "message": message}
    assert resolver.calls == []


@pytest.mark.parametrize(
    "error,status,code,message",
    [
        (PrivateContentError(), 400, "private_content", "暂不支持私密内容"),
        (ParseFailedError(), 400, "parse_failed", "暂时解析失败，请稍后再试"),
        (UpstreamNetworkError(), 502, "network_error", "网络出了点问题，请重试"),
        (RateLimitedError(), 429, "rate_limited", "操作太频繁了，请稍后再试"),
    ],
)
def test_resolver_failures_surface_as_the_agreed_copy(error, status, code, message):
    with make_client(StubResolver(error=error)) as client:
        response = client.post("/api/instagram/parse", json={"url": GOOD_URL})
    assert response.status_code == status
    assert response.json() == {"code": code, "message": message}


def test_a_missing_body_field_is_not_a_500():
    with make_client() as client:
        response = client.post("/api/instagram/parse", json={})
    assert response.status_code == 400
    assert response.json()["message"] == "这好像不是有效的 Instagram 链接"


def test_an_absurdly_long_payload_is_rejected_safely():
    with make_client() as client:
        response = client.post("/api/instagram/parse", json={"url": "https://www.instagram.com/p/" + "a" * 400})
    assert response.status_code == 400


def test_parse_timeout_is_enforced():
    class SlowResolver(StubResolver):
        def resolve(self, url):
            time.sleep(1.4)
            return resolved_media("image")

    with make_client(SlowResolver(), parse_timeout=1) as client:
        response = client.post("/api/instagram/parse", json={"url": GOOD_URL})
    assert response.status_code == 504
    assert response.json() == {"code": "timeout", "message": "暂时解析失败，请稍后再试"}


def test_an_unexpected_crash_never_leaks_internals():
    class BrokenResolver(StubResolver):
        def resolve(self, url):
            raise IndexError("list index out of range in parth_dl/core.py line 999")

    client = make_client(BrokenResolver(), raise_server_exceptions=False)
    with client:
        response = client.post("/api/instagram/parse", json={"url": GOOD_URL})
    assert response.status_code == 500
    body = response.json()
    assert body == {"code": "server_error", "message": "暂时解析失败，请稍后再试"}
    for forbidden in ("Traceback", "parth_dl", "IndexError", "line 999"):
        assert forbidden not in json.dumps(body, ensure_ascii=False)


# --------------------------------------------------------------------------
# media endpoint
# --------------------------------------------------------------------------

def parsed_urls(client: TestClient) -> list[str]:
    return media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())


def test_parse_then_download_through_our_own_domain():
    transport = mock_transport(
        lambda request: httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})
    )
    with make_client(StubResolver(resolved_media("image")), transport=transport) as client:
        url = parsed_urls(client)[0]
        assert url.startswith("https://ins.example.test/media/")
        download = client.get(url.replace("https://ins.example.test", ""))
    assert download.status_code == 200
    assert download.content == JPEG
    assert download.headers["content-type"] == "image/jpeg"
    assert download.headers["accept-ranges"] == "bytes"
    assert 'filename="ins_AbC123def_1.jpg"' in download.headers["content-disposition"]


def test_video_bytes_come_back_as_mp4():
    transport = mock_transport(
        lambda request: httpx.Response(200, content=MP4, headers={"content-type": "video/mp4"})
    )
    resolver = StubResolver(resolved_media("video"))
    with make_client(resolver, transport=transport) as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
        download = client.get(url.replace("https://ins.example.test", ""))
    assert download.status_code == 200
    assert download.headers["content-type"] == "video/mp4"
    assert download.headers["content-disposition"].endswith(".mp4\"")


def test_media_range_request():
    def handler(request):
        return httpx.Response(
            206, content=MP4[:8], headers={"content-type": "video/mp4", "content-range": "bytes 0-7/9999"}
        )

    transport = mock_transport(handler)
    resolver = StubResolver(resolved_media("video"))
    with make_client(resolver, transport=transport) as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
        partial = client.get(url.replace("https://ins.example.test", ""), headers={"Range": "bytes=0-7"})
    assert partial.status_code == 206
    assert partial.headers["content-range"] == "bytes 0-7/9999"


# --------------------------------------------------------------------------
# 反代/隧道下的地址拼接（Cloudflare Tunnel 会终结 TLS 再用 http 转给本机）
# --------------------------------------------------------------------------

def test_forwarded_https_is_used_when_the_proxy_is_trusted():
    with make_client(public_base_url="", trust_proxy_headers=True) as client:
        body = client.post(
            "/api/instagram/parse", json={"url": GOOD_URL}, headers={"X-Forwarded-Proto": "https"}
        ).json()
    assert body["items"][0]["url"].startswith("https://testserver/media/")


def test_forwarded_headers_are_ignored_when_no_proxy_is_trusted():
    with make_client(public_base_url="", trust_proxy_headers=False) as client:
        body = client.post(
            "/api/instagram/parse", json={"url": GOOD_URL}, headers={"X-Forwarded-Proto": "https"}
        ).json()
    assert body["items"][0]["url"].startswith("http://testserver/media/")


def test_a_junk_forwarded_scheme_cannot_be_injected_into_the_url():
    with make_client(public_base_url="", trust_proxy_headers=True) as client:
        body = client.post(
            "/api/instagram/parse",
            json={"url": GOOD_URL},
            headers={"X-Forwarded-Proto": "javascript:alert(1)"},
        ).json()
    assert body["items"][0]["url"].startswith("http://testserver/media/")


def test_public_base_url_still_wins_over_everything_else():
    with make_client(public_base_url="https://ins.example.test", trust_proxy_headers=True) as client:
        body = client.post(
            "/api/instagram/parse", json={"url": GOOD_URL}, headers={"X-Forwarded-Proto": "http"}
        ).json()
    assert body["items"][0]["url"].startswith("https://ins.example.test/media/")


def test_media_can_switch_to_attachment_for_browser_download():
    transport = mock_transport(
        lambda request: httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})
    )
    with make_client(transport=transport) as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
        path = url.replace("https://ins.example.test", "")
        preview = client.get(path)
        download = client.get(path, params={"dl": "1"})
    assert preview.headers["content-disposition"].startswith("inline;")
    assert download.headers["content-disposition"].startswith('attachment; filename="ins_AbC123def_1.jpg"')
    assert download.content == JPEG


def test_web_page_is_served_so_a_link_can_be_shared():
    with make_client() as client:
        root = client.get("/", follow_redirects=False)
        page = client.get("/app/")
        script = client.get("/app/app.js")
        styles = client.get("/app/style.css")
    assert root.status_code in (302, 307)
    assert root.headers["location"] == "/app/"
    assert page.status_code == 200
    assert "INS 下载" in page.text
    assert script.status_code == 200 and "api/instagram/parse" in script.text
    assert styles.status_code == 200


def test_a_flaky_cdn_connection_is_retried_before_the_mini_program_sees_it():
    attempts = []

    def handler(request):
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ReadError("connection reset by peer")
        return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})

    with make_client(transport=mock_transport(handler)) as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
        response = client.get(url.replace("https://ins.example.test", ""))
    assert response.status_code == 200
    assert response.content == JPEG
    assert len(attempts) == 2


def test_an_unreachable_cdn_edge_still_gives_the_mini_program_a_clean_answer():
    def handler(request):
        raise httpx.ConnectError("unable to connect to host")

    with make_client(transport=mock_transport(handler)) as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
        response = client.get(url.replace("https://ins.example.test", ""))
    assert response.status_code == 502
    assert response.json() == {"code": "media_fetch_failed", "message": "暂时解析失败，请稍后再试"}


def test_a_weird_range_header_is_ignored_rather_than_forwarded():
    seen = {}

    def handler(request):
        seen["range"] = request.headers.get("range")
        return httpx.Response(200, content=MP4, headers={"content-type": "video/mp4"})

    resolver = StubResolver(resolved_media("video"))
    with make_client(resolver, transport=mock_transport(handler)) as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
        client.get(url.replace("https://ins.example.test", ""), headers={"Range": "bytes=0-1, 5-9"})
    assert seen["range"] is None


def test_an_unknown_or_tampered_media_token_is_refused():
    transport = mock_transport(lambda request: httpx.Response(200, content=JPEG))
    with make_client(transport=transport) as client:
        for bad in (
            "/media/nope/x.jpg",
            "/media/abc.def/x.jpg",
            "/media/" + "A" * 3000 + "/x.jpg",
        ):
            response = client.get(bad)
            assert response.status_code == 400, bad
            assert response.json()["code"] == "invalid_media"


def test_media_urls_end_with_the_real_file_extension():
    """WeChat picks the file type from the URL suffix, so it has to be there."""
    with make_client(StubResolver(resolved_media("image", "video"))) as client:
        urls = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())
    assert urls[0].endswith("/ins_AbC123def_1.jpg"), urls[0]
    assert urls[1].endswith("/ins_AbC123def_2.mp4"), urls[1]
    assert "/media/" in urls[0]


def test_the_trailing_filename_cannot_steal_the_download():
    """The name is cosmetic: the signed token, not the URL, decides what is fetched."""
    transport = mock_transport(
        lambda request: httpx.Response(200, content=MP4, headers={"content-type": "video/mp4"})
    )
    with make_client(StubResolver(resolved_media("image")), transport=transport) as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
        path = url.replace("https://ins.example.test", "")
        assert path.endswith(".jpg")
        sneaky = client.get(path.replace(".jpg", ".mp4"))
    assert sneaky.status_code == 415, "声明是图片却返回视频字节，必须拒绝"


def test_a_token_signed_for_another_server_is_refused():
    transport = mock_transport(lambda request: httpx.Response(200, content=JPEG))
    with make_client(transport=transport, secret_key="key-A-012345678901234567890123456789") as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
    with make_client(transport=transport, secret_key="key-B-012345678901234567890123456789") as client:
        response = client.get(url.replace("https://ins.example.test", ""))
    assert response.status_code == 400


def test_media_download_reports_upstream_expiry_as_a_reparse_hint():
    transport = mock_transport(lambda request: httpx.Response(404, content=b"gone"))
    with make_client(transport=transport) as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
        response = client.get(url.replace("https://ins.example.test", ""))
    assert response.status_code == 400
    assert response.json() == {"code": "invalid_media", "message": "链接已失效，请重新解析"}


def test_oversized_media_is_refused_with_a_clear_message():
    transport = mock_transport(
        lambda request: httpx.Response(200, content=JPEG * 500, headers={"content-type": "image/jpeg"})
    )
    with make_client(transport=transport, max_media_bytes=2048) as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
        response = client.get(url.replace("https://ins.example.test", ""))
    assert response.status_code == 413
    assert response.json() == {"code": "media_too_large", "message": "文件太大，暂时无法保存"}


# --------------------------------------------------------------------------
# rate limiting
# --------------------------------------------------------------------------

def test_parse_is_rate_limited_per_client():
    transport = mock_transport(lambda request: httpx.Response(200, content=JPEG))
    with make_client(
        transport=transport, rate_limit_enabled=True, parse_limit_per_min=2, media_limit_per_min=5
    ) as client:
        statuses = [client.post("/api/instagram/parse", json={"url": GOOD_URL}).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]
    limited = client.post("/api/instagram/parse", json={"url": GOOD_URL})
    assert limited.json() == {"code": "rate_limited", "message": "操作太频繁了，请稍后再试"}


def test_rate_limiting_can_be_turned_off_for_local_development():
    with make_client(rate_limit_enabled=False, parse_limit_per_min=1) as client:
        codes = [client.post("/api/instagram/parse", json={"url": GOOD_URL}).status_code for _ in range(4)]
    assert set(codes) == {200}


def test_media_and_parse_buckets_are_independent():
    transport = mock_transport(
        lambda request: httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})
    )
    with make_client(transport=transport, rate_limit_enabled=True, parse_limit_per_min=1, media_limit_per_min=50) as client:
        url = media_urls(client.post("/api/instagram/parse", json={"url": GOOD_URL}).json())[0]
        assert client.post("/api/instagram/parse", json={"url": GOOD_URL}).status_code == 429
        assert client.get(url.replace("https://ins.example.test", "")).status_code == 200
