"""图片省流量档（?lite=1）。

免费 Cloudflare 隧道实测只有 ~20 KB/s：一张 1.8MB 的原图要等 90 秒，视频要 10 分钟。
网页版是"出门应急"那条路，给它一档长边 1080 的重编码；小程序走局域网，继续拿原图。
"""

from __future__ import annotations

import io

import pytest
from PIL import Image
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.image_lite import MAX_TRACKED_BYTES, shrink_image
from tests.conftest import StubResolver, make_settings, mock_transport, resolved_media


def make_jpeg(width: int, height: int) -> bytes:
    """A gradient big enough that JPEG actually has something to shrink."""
    pixels = bytes((x * 3 + y * 5) % 256 for y in range(0, height, 7) for x in range(0, width, 7))
    small = Image.frombytes("L", (width // 7 or 1, height // 7 or 1), pixels[: (width // 7) * (height // 7)])
    img = small.resize((width, height))
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def edge_of(data: bytes) -> tuple[int, int, str]:
    with Image.open(io.BytesIO(data)) as img:
        return img.width, img.height, img.format


# ---------------------------------------------------------------------------
# 纯函数
# ---------------------------------------------------------------------------
def test_large_image_is_shrunk_to_the_long_edge_cap():
    original = make_jpeg(1440, 1800)
    lite = shrink_image(original, max_edge=1080, quality=82)
    width, height, fmt = edge_of(lite)
    assert max(width, height) <= 1080, (width, height)
    assert fmt == "JPEG"
    assert len(lite) < len(original) * 0.6, f"{len(original)} -> {len(lite)}，省得不够"


def test_already_small_image_is_returned_untouched():
    original = make_jpeg(320, 240)
    assert shrink_image(original, max_edge=1080, quality=82) == original


def test_broken_input_falls_back_to_the_original_bytes():
    """压缩是锦上添花，绝不能因为它把一张本来能看的图变成 500。"""
    garbage = b"not really a jpeg"
    assert shrink_image(garbage, max_edge=1080, quality=82) == garbage


def test_transparency_is_kept_for_png_and_webp():
    """PNG 压成 JPEG 会把透明底变成黑底，所以这类图要保留 alpha。"""
    img = Image.new("RGBA", (1600, 1600), (255, 0, 0, 128))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    out = shrink_image(buf.getvalue(), max_edge=1080, quality=82)
    _, _, fmt = edge_of(out)
    assert fmt == "PNG"
    assert max(edge_of(out)[:2]) <= 1080


def test_absurdly_large_input_is_refused_without_being_decoded():
    assert shrink_image(b"\x00" * 10, max_edge=1080, quality=82, source_len=MAX_TRACKED_BYTES + 1) == b"\x00" * 10


# ---------------------------------------------------------------------------
# 接口层
# ---------------------------------------------------------------------------
BIG = make_jpeg(1440, 1800)


def _client() -> TestClient:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=BIG, headers={"content-type": "image/jpeg"})

    return TestClient(create_app(make_settings(), resolver=StubResolver(resolved_media("image")),
                                 http_transport=mock_transport(handler)))


def _media_url(client: TestClient) -> str:
    payload = client.post("/api/instagram/parse",
                          json={"url": "https://www.instagram.com/p/AbC123def/"}).json()
    url = payload["items"][0]["url"]
    return url[url.find("/media/"):]


def test_lite_query_returns_a_smaller_jpeg():
    client = _client()
    with client:
        path = _media_url(client)
        full = client.get(path)
        lite = client.get(path + "?lite=1")
    assert full.status_code == 200 and lite.status_code == 200
    assert len(lite.content) < len(full.content)
    assert lite.headers["content-type"] == "image/jpeg"
    assert int(lite.headers["content-length"]) == len(lite.content)
    assert max(edge_of(lite.content)[:2]) <= 1080


def test_default_request_still_gets_the_original():
    client = _client()
    with client:
        path = _media_url(client)
        assert client.get(path).content == BIG


def test_lite_switch_can_be_turned_off_by_config():
    app = create_app(make_settings(image_lite_enabled=False),
                     resolver=StubResolver(resolved_media("image")),
                     http_transport=mock_transport(
                         lambda request: __import__("httpx").Response(
                             200, content=BIG, headers={"content-type": "image/jpeg"})))
    client = TestClient(app)
    with client:
        path = _media_url(client)
        assert client.get(path + "?lite=1").content == BIG


def test_videos_ignore_the_lite_flag():
    app = create_app(make_settings(),
                     resolver=StubResolver(resolved_media("video")),
                     http_transport=mock_transport(
                         lambda request: __import__("httpx").Response(
                             200, content=b"\x00\x00\x00\x18ftypmp42" + b"v" * 4096,
                             headers={"content-type": "video/mp4"})))
    client = TestClient(app)
    with client:
        path = _media_url(client)
        lite = client.get(path + "?lite=1")
    assert lite.status_code == 200
    assert lite.headers["content-type"] == "video/mp4"
    assert lite.content.startswith(b"\x00\x00\x00\x18ftyp")


def test_lite_renames_the_download_suffix_to_match_the_real_bytes():
    """PNG 压完可能是 JPEG，文件名后缀还写 .png 会让相册/下游按错格式处理。"""
    import httpx

    png = io.BytesIO()
    Image.new("RGB", (1440, 1800), (10, 20, 30)).save(png, format="PNG")
    app = create_app(make_settings(),
                     resolver=StubResolver(resolved_media("image")),
                     http_transport=mock_transport(
                         lambda request: httpx.Response(200, content=png.getvalue(),
                                                        headers={"content-type": "image/png"})))
    client = TestClient(app)
    with client:
        path = _media_url(client)
        lite = client.get(path + "?lite=1")
    assert 'filename="' in lite.headers["content-disposition"]
    assert lite.headers["content-disposition"].endswith('.jpg"'), lite.headers["content-disposition"]
    assert edge_of(lite.content)[2] == "JPEG"


# ---------------------------------------------------------------------------
# 2026-10-08 复查：压缩永远只能锦上添花——既不能变成 500，也不能换掉画面
# ---------------------------------------------------------------------------
def _png_claiming(width: int, height: int) -> bytes:
    """A few dozen bytes whose header claims an enormous picture."""
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


def test_a_picture_that_only_claims_to_be_huge_is_never_decoded():
    """「10000x10000」是几十个字节的 PNG 头可以说出来的话，信了就是几百兆内存。"""
    wide = _png_claiming(10000, 10000)  # 100M 像素：Pillow 只警告，照样给你解码
    assert shrink_image(wide, max_edge=1080, quality=82) is wide

    bomb = _png_claiming(30000, 30000)  # 超出 Pillow 两倍红线：抛的又不是 OSError
    assert shrink_image(bomb, max_edge=1080, quality=82) is bomb


def _animated(fmt: str) -> bytes:
    first = Image.new("P", (1440, 1800), 30)
    second = Image.new("P", (1440, 1800), 200)
    buf = io.BytesIO()
    first.save(buf, format=fmt, save_all=True, append_images=[second], duration=200, loop=0)
    return buf.getvalue()


@pytest.mark.parametrize("fmt", ["GIF", "WEBP"])
def test_animated_pictures_are_left_alone(fmt):
    """动图压成静帧不是省流量，是换了张图；而且 Pillow 打开 GIF 时还数不出帧数。"""
    data = _animated(fmt)
    assert shrink_image(data, max_edge=1080, quality=82) is data


def test_exif_orientation_is_applied_before_the_size_cap():
    """带旋转标记的图：不先转就压错边，发出去还是躺着的。"""
    exif = Image.Exif()
    exif[274] = 6  # Orientation 6 = 需要顺时针转 90°
    buf = io.BytesIO()
    Image.new("RGB", (900, 1800), (20, 120, 220)).save(buf, format="JPEG", quality=95, exif=exif)
    width, height, _fmt = edge_of(shrink_image(buf.getvalue(), max_edge=1080, quality=82))
    assert width > height, f"旋转标记没生效，压出来是 {width}x{height}"
