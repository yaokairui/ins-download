"""Live acceptance check: real Instagram links through the real pipeline.

Nothing is mocked here. For every link it runs
    POST /api/instagram/parse  ->  GET /media/{token} (Range bytes=0-1023)
and prints what a user would actually see.

    python scripts/live_check.py
    python scripts/live_check.py "https://www.instagram.com/reel/xxxx/" ...
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SECRET_KEY", "live-check-only-not-a-real-secret")
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")

from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.media_proxy import _magic_ok  # noqa: E402

CASES = [
    ("单张公开图片", "https://www.instagram.com/p/DSvblFnCXSq/"),
    ("公开 Reel（视频）", "https://www.instagram.com/reel/DTqr4mTElos/"),
    ("5 图 Carousel", "https://www.instagram.com/p/DTVnCGLlTg9/"),
    ("图片+视频混合 Carousel", "https://www.instagram.com/p/DUrhXmwEUF_/"),
    ("20 图 Carousel", "https://www.instagram.com/p/DcyryRhEWuk/"),
    ("Story（应拒绝）", "https://www.instagram.com/stories/nasa/1234567890/"),
    ("主页链接（应拒绝）", "https://www.instagram.com/nasa/"),
    ("非 Instagram 链接", "https://www.tiktok.com/@user/video/123"),
    ("取不到的帖子（无效/已删除）", "https://www.instagram.com/p/AAAAAAAAAAA/"),
]
# 私密内容需要你自己提供链接：匿名请求无法区分「私密」和「已删除」。
private_case = os.getenv("INS_PRIVATE_TEST_URL")
if private_case:
    CASES.insert(5, ("私密帖子", private_case))


def check(client: TestClient, label: str, url: str) -> bool:
    response = client.post("/api/instagram/parse", json={"url": url})
    if response.status_code != 200:
        body = response.json()
        print(f"  [{'REJECT' if response.status_code < 500 else 'FAIL '}] {label}: "
              f"{response.status_code} {body.get('code')} -> {body.get('message')}")
        return response.status_code < 500

    data = response.json()
    kinds = [item["type"] for item in data["items"]]
    print(f"  [ OK   ] {label}: type={data['type']} items={len(kinds)} {kinds} "
          f"uploader=@{data.get('uploader')}")
    leaks = [item["url"] for item in data["items"] if "instagram.com" in item["url"] or "cdn" in item["url"]]
    if leaks:
        print(f"  [FAIL  ]   代理地址泄漏了 Instagram 直链: {leaks[0][:80]}")
        return False

    for item in data["items"]:
        path = urlparse(item["url"]).path
        media = client.get(path, headers={"Range": "bytes=0-1023"})
        ok = media.status_code in (200, 206)
        size = len(media.content)
        print(f"          #{item['index']} {item['type']:5s} -> HTTP {media.status_code} "
              f"{media.headers.get('content-type')} {size}B host={media.url.host}")
        if not ok:
            print(f"          {media.text[:200]}")
            return False
        if "instagram" in str(media.url):
            print("  [FAIL  ]   下载域名不是自己的域名")
            return False

    # Save the first item in full: the album ultimately receives these exact bytes.
    first = data["items"][0]
    full = client.get(urlparse(first["url"]).path)
    body = full.content
    # 用后端同一套字节判断，别在这里再写一份：上一版只认 JPEG 和 "ftyp in 前 12
    # 字节"（子串），PNG/WEBP 会被自己的验收脚本判成失败。
    magic_ok = _magic_ok(body[:12], first["type"])
    out = Path(os.getenv("LIVE_CHECK_DIR", "live-out")) / f"live_{data['shortcode']}_{first['index']}"
    out = out.with_suffix(".jpg" if first["type"] == "image" else ".mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(body)
    declared = full.headers.get("content-length")
    print(f"          完整下载 #{first['index']}: HTTP {full.status_code} {len(body)}B "
          f"(content-length={declared}) 签名校验={'通过' if magic_ok else '失败'} -> {out.resolve()}")
    return magic_ok and declared == str(len(body))


def main(argv: list[str]) -> int:
    settings = get_settings()
    cases = [(f"自定义 {i+1}", u) for i, u in enumerate(argv)] or CASES
    app = create_app(settings)
    passed = 0
    with TestClient(app, base_url=settings.public_base_url or "http://testserver") as client:
        print(f"resolver={app.state.resolver.name} base={settings.public_base_url or '(from request)'}")
        for label, url in cases:
            print(f"\n{label}\n  {url}")
            try:
                passed += check(client, label, url)
            except Exception as exc:  # noqa: BLE001 - the check must report, not crash
                print(f"  [FAIL  ] {type(exc).__name__}: {exc}")
    print(f"\n{passed}/{len(cases)} 条通过")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
