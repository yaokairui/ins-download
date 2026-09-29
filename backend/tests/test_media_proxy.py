"""SSRF, token abuse and media integrity tests for the proxy layer."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.errors import (
    MediaFetchError,
    MediaTooLargeError,
    RateLimitedError,
    TokenError,
    UnsafeMediaError,
    UnsupportedMediaTypeError,
)
from app.services.media_proxy import (
    MediaTarget,
    fetch_media,
    host_allowed,
    target_from_token,
    validate_media_source,
)
from app.utils.tokens import issue_token, verify_token
from app.config import Settings
from conftest import CDN_IMAGE, JPEG, MP4, make_settings, mock_transport

CDN_MP4 = "https://scontent-lga3-1.cdninstagram.com/o1/v/t2/f2/m86/b.mp4?oh=abc"


def fetch(
    handler,
    *,
    source: str = CDN_IMAGE,
    kind: str = "image",
    range_header: str | None = None,
    settings: "Settings | None" = None,
):
    settings = settings or make_settings()
    target = MediaTarget(url=source, media_type=kind, filename="ins_ab_1.mp4", range_header=range_header)

    async def go():
        async with httpx.AsyncClient(transport=mock_transport(handler)) as client:
            return await fetch_media(target, settings, client)

    return asyncio.run(go())


# --------------------------------------------------------------------------
# URL validation (SSRF)
# --------------------------------------------------------------------------

SAFE = [
    CDN_IMAGE,
    CDN_MP4,
    "https://instagram.com/a.jpg",
    "https://scontent.fdel1-2.fbcdn.net/o1/v/t16/f1/x.mp4",
    "https://scontent.cdninstagram.com/x.jpg",
    "https://cdninstagram.com/x.jpg",
]

ATTACKS = [
    "",
    None,
    "http://scontent.cdninstagram.com/x.jpg",
    "file:///etc/passwd",
    "gopher://scontent.cdninstagram.com/x",
    "https://169.254.169.254/latest/meta-data/",
    "https://127.0.0.1:8000/media/abc",
    "https://10.0.0.5/x.jpg",
    "https://[::1]/x.jpg",
    "https://localhost/x.jpg",
    "https://ns.example.internal/x",
    "https://cdninstagram.com.evil.test/x.jpg",
    "https://notcdninstagram.com/x.jpg",
    "https://evil.test/?redirect=https%3A%2F%2Fcdninstagram.com%2Fx",
    "https://user:pw@cdninstagram.com/x.jpg",
    "https://cdninstagram.com:8443/x.jpg",
    "https://cdninstagram.com/x.jpg\nhttp://evil.test/",
    "https://\u200bcdninstagram.com/x.jpg",
    "https://cdninstagram.com/" + "a" * 5000,
]


@pytest.mark.parametrize("url", SAFE)
def test_meta_cdn_hosts_are_accepted(url):
    assert validate_media_source(url) == url


@pytest.mark.parametrize("url", ATTACKS)
def test_anything_else_is_refused(url):
    with pytest.raises(UnsafeMediaError):
        validate_media_source(url)


@pytest.mark.parametrize(
    "host", ["cdninstagram.com", "a.b.cdninstagram.com", "fbcdn.net", "instagram.com", "INSTAGRAM.COM"]
)
def test_host_allowlist_accepts_exact_hosts_and_subdomains(host):
    assert host_allowed(host) is True


@pytest.mark.parametrize(
    "host",
    [
        "cdninstagram.com.evil.test",
        "evilcdninstagram.com",
        "cdninstagram\ncdninstagram.com",
        "127.0.0.1",
        "::1",
        "",
        ".",
        "localhost",
        "instagr.am",
    ],
)
def test_host_allowlist_rejects_lookalikes(host):
    assert host_allowed(host) is False


# --------------------------------------------------------------------------
# Tokens
# --------------------------------------------------------------------------

def sign(settings, source: str, kind: str = "image", **extra) -> str:
    return issue_token({"u": source, "k": kind, "s": "AbC", "i": 0, **extra}, settings.secret_key, settings.token_ttl)


def test_a_payload_resigned_with_another_key_is_rejected():
    settings = make_settings()
    token = sign(settings, CDN_IMAGE)
    payload = verify_token(token, settings.secret_key)
    forged = issue_token(
        {**payload, "u": "https://169.254.169.254/latest/meta-data/"}, "another-secret-key", 60
    )
    with pytest.raises(TokenError):
        verify_token(forged, settings.secret_key)


def test_expired_token_is_rejected():
    settings = make_settings(token_ttl=-5)
    with pytest.raises(TokenError):
        target_from_token(sign(settings, CDN_IMAGE), settings)


@pytest.mark.parametrize("bad", ["", "abc", "abc.", ".", "a" * 5000, "notbase64!!!.signature", "%%%.%%%"])
def test_garbage_token_is_rejected(bad):
    with pytest.raises(TokenError):
        target_from_token(bad, make_settings())


def test_token_signed_for_an_internal_url_is_still_refused_at_fetch_time():
    """Signature validity is not enough: the host is re-checked on every fetch."""
    settings = make_settings()
    token = sign(settings, "https://169.254.169.254/latest/meta-data/")
    with pytest.raises(UnsafeMediaError):
        target_from_token(token, settings)


def test_download_filename_is_sanitised_and_typed():
    settings = make_settings()
    target = target_from_token(sign(settings, CDN_IMAGE, s='../../etc/pass";x'), settings)
    assert "/" not in target.filename and ".." not in target.filename and ";" not in target.filename
    assert target.filename.startswith("ins_") and target.filename.endswith(".jpg")
    video = target_from_token(sign(settings, CDN_MP4, kind="video"), settings)
    assert video.filename.endswith(".mp4")


# --------------------------------------------------------------------------
# Fetching
# --------------------------------------------------------------------------

def test_image_fetch_returns_bytes_and_client_headers():
    result = fetch(lambda request: httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"}))
    assert result.body == JPEG
    assert result.status == 200
    assert result.headers["Content-Type"] == "image/jpeg"
    assert result.headers["Content-Length"] == str(len(JPEG))
    assert result.headers["Content-Disposition"].startswith('inline; filename="ins_ab_1')


def test_upstream_request_looks_like_a_browser_and_keeps_no_signed_url():
    seen = {}

    def handler(request):
        seen["headers"] = dict(request.headers)
        seen["url"] = str(request.url)
        return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})

    fetch(handler)
    assert "instagram.com/" in seen["headers"]["referer"]
    assert seen["headers"]["user-agent"].startswith("Mozilla/5.0 (iPhone")
    assert "range" not in seen["headers"]


def test_size_cap_stops_an_oversized_object():
    handler = lambda request: httpx.Response(200, content=JPEG * 200, headers={"content-type": "image/jpeg"})
    with pytest.raises(MediaTooLargeError):
        fetch(handler, settings=make_settings(max_media_bytes=2048))


def test_declared_content_length_is_checked_before_reading_the_body():
    handler = lambda request: httpx.Response(
        200, headers={"content-type": "image/jpeg", "content-length": str(99_999_999)}, content=b""
    )
    with pytest.raises(MediaTooLargeError):
        fetch(handler, settings=make_settings(max_media_bytes=4096))


def test_content_type_must_be_media_at_all():
    handler = lambda request: httpx.Response(200, content=b"<html>login wall</html>", headers={"content-type": "text/html"})
    with pytest.raises(UnsupportedMediaTypeError):
        fetch(handler)


def test_bytes_must_match_the_claimed_media_kind():
    handler = lambda request: httpx.Response(200, content=b"var x = 1;", headers={"content-type": "video/mp4"})
    with pytest.raises(UnsupportedMediaTypeError):
        fetch(handler, source=CDN_MP4, kind="video")


def test_a_broken_connection_is_retried_once():
    attempts = []

    def handler(request):
        attempts.append(str(request.url))
        if len(attempts) == 1:
            raise httpx.ConnectError("connection reset by peer")
        return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})

    assert fetch(handler).body == JPEG
    assert len(attempts) == 2


def test_an_unreachable_cdn_edge_fails_with_safe_copy():
    attempts = []

    def handler(request):
        attempts.append(1)
        raise httpx.ConnectError("unable to connect to host")

    with pytest.raises(MediaFetchError) as excinfo:
        fetch(handler)
    assert len(attempts) == 2, "只重试一次，不能无限打"
    assert excinfo.value.message == "暂时解析失败，请稍后再试"
    assert "ConnectError" in excinfo.value.detail


def test_empty_body_is_a_failure_not_an_empty_album_file():
    handler = lambda request: httpx.Response(200, content=b"", headers={"content-type": "image/jpeg"})
    with pytest.raises(MediaFetchError):
        fetch(handler)


def test_redirect_off_the_allowlist_is_refused():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if "a.jpg" in request.url.path:
            return httpx.Response(302, headers={"location": "https://169.254.169.254/latest/meta-data/"})
        return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})

    with pytest.raises(UnsafeMediaError):
        fetch(handler)
    assert calls == [CDN_IMAGE], "the disallowed host must never be requested"


def test_infinite_redirect_loop_is_capped():
    handler = lambda request: httpx.Response(302, headers={"location": "https://cdninstagram.com/x.jpg"})
    with pytest.raises(UnsafeMediaError):
        fetch(handler)


def test_relative_redirect_within_the_allowlist_is_followed():
    def handler(request):
        if "a.jpg" in request.url.path:
            return httpx.Response(301, headers={"location": "/v/b.jpg"})
        return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})

    assert fetch(handler).body == JPEG


@pytest.mark.parametrize(
    "status,expected",
    [
        (404, TokenError),
        (410, TokenError),
        (403, TokenError),
        (429, RateLimitedError),
        (500, MediaFetchError),
        (503, MediaFetchError),
    ],
)
def test_upstream_failures_map_to_safe_errors(status, expected):
    with pytest.raises(expected):
        fetch(lambda request: httpx.Response(status, content=b"nope"))


def test_range_requests_are_forwarded_and_returned_as_partial():
    seen = {}

    def handler(request):
        seen["range"] = request.headers.get("range")
        return httpx.Response(
            206,
            content=MP4[:16],
            headers={"content-type": "video/mp4", "content-range": "bytes 0-15/99999"},
        )

    result = fetch(handler, source=CDN_MP4, kind="video", range_header="bytes=0-15")
    assert seen["range"] == "bytes=0-15"
    assert result.status == 206
    assert result.headers["Content-Range"] == "bytes 0-15/99999"
    assert result.headers["Accept-Ranges"] == "bytes"


def test_a_partial_answer_to_a_full_request_is_rejected():
    handler = lambda request: httpx.Response(
        206, content=MP4[:16], headers={"content-type": "video/mp4", "content-range": "bytes 0-15/99999"}
    )
    with pytest.raises(MediaFetchError):
        fetch(handler, source=CDN_MP4, kind="video")
