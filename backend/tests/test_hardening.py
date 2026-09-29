"""Adversarial-review regressions (see docs/superpowers/plans/2026-09-29-adversarial-hardening.md).

Every test here reproduces a concrete attack or a real misbehaviour found while
reviewing the service as if it were already exposed on the public internet.
"""

from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config
from app.errors import UnsafeMediaError
from app.main import create_app
from app.services.media_proxy import media_filename, validate_media_source
from app.services.rate_limit import InMemoryRateLimiter
from app.services.resolvers.base import InstagramResolver, ResolvedMedia
from tests.conftest import CDN_IMAGE, StubResolver, make_settings, resolved_media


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
