"""The adapter contract: parth-dl's shapes and exceptions in, our model out."""

from __future__ import annotations

import pytest
from parth_dl import DownloadError, NetworkError, RateLimitError, ValidationError

from app.errors import AppError, ParseFailedError
from app.services.resolvers.parthdl import (
    ParthDlResolver,
    extension_for,
    normalize_info,
    pick_best,
)


def fake_downloader(info=None, error=None):
    class Fake:
        def __init__(self):
            self.urls = []

        def get_info(self, url):
            self.urls.append(url)
            if error:
                raise error
            return info

    holder = {}

    def factory():
        if "obj" not in holder:
            holder["obj"] = Fake()
        return holder["obj"]

    factory.last = lambda: holder.get("obj")
    return factory


def api_info(*entries, code="XyZ123", declared="carousel", duration=8.0, uploader="nasa"):
    """A payload shaped exactly like parth-dl's get_info() result."""
    return {
        "id": code,
        "title": " caption text ",
        "entries": list(entries),
        "thumbnail": "https://scontent.cdninstagram.com/cover.jpg",
        "duration": duration,
        "uploader": uploader,
        "type": declared,
        "formats": [],
        "images": [],
    }


def image_entry(width=320, url="https://scontent.cdninstagram.com/i320.jpg"):
    return {
        "kind": "image",
        "formats": [
            {"url": url, "width": width, "height": width, "format_id": "a"},
            {"url": url.replace(str(width), "1080"), "width": 1080, "height": 1080, "format_id": "b"},
        ],
    }


def video_entry(url="https://scontent.cdninstagram.com/v.mp4"):
    return {
        "kind": "video",
        "formats": [{"url": url, "width": 720, "height": 1280, "format_id": "v"}],
    }


# --------------------------------------------------------------------------
# normalize_info
# --------------------------------------------------------------------------

def test_single_image_post():
    media = normalize_info(api_info(image_entry(), declared="image"))
    assert media.type == "image"
    assert len(media.items) == 1
    assert media.items[0].type == "image"
    assert media.shortcode == "XyZ123"
    assert media.uploader == "nasa"
    assert media.title == "caption text"


def test_single_video_post_keeps_duration():
    media = normalize_info(api_info(video_entry(), declared="video"))
    assert media.type == "video"
    assert media.duration == 8.0
    assert media.items[0].duration == 8.0


def test_carousel_order_and_mixed_types_are_preserved():
    """Acceptance case 5: a mixed image+video carousel must keep Instagram's order."""
    media = normalize_info(
        api_info(video_entry("https://scontent.cdninstagram.com/a.mp4"), image_entry(), video_entry("https://scontent.cdninstagram.com/c.mp4"))
    )
    assert media.type == "carousel"
    assert [i.type for i in media.items] == ["video", "image", "video"]
    assert [i.index for i in media.items] == [0, 1, 2]
    assert media.items[0].source_url.endswith("a.mp4")
    assert media.items[2].source_url.endswith("c.mp4")


def test_the_highest_resolution_candidate_wins():
    media = normalize_info(api_info(image_entry(width=320), declared="image"))
    assert "1080" in media.items[0].source_url
    assert media.items[0].width == 1080


def test_entries_without_a_usable_url_are_dropped_not_emitted():
    broken = {"kind": "image", "formats": [{"url": None, "width": 1, "height": 1}]}
    media = normalize_info(api_info(broken, image_entry(), declared="carousel"))
    assert len(media.items) == 1
    assert media.type == "image"  # only one item survived, so it is no longer a carousel


def test_an_entry_list_with_nothing_downloadable_fails_safely():
    with pytest.raises(ParseFailedError) as excinfo:
        normalize_info(api_info(declared="carousel"))
    assert excinfo.value.message == "暂时解析失败，请稍后再试"


def test_unknown_post_type_is_coerced():
    media = normalize_info({**api_info(image_entry(), declared="weird"), "type": "sponsored"})
    assert media.type == "image"


def test_titles_are_capped():
    payload = api_info(image_entry(), declared="image")
    payload["title"] = "x" * 5000
    assert len(normalize_info(payload).title) == 300


def test_pick_best_and_extension_helpers():
    assert pick_best([]) is None
    assert pick_best([{"url": "", "width": 9, "height": 9}]) is None
    assert pick_best([{"url": "u", "width": 1}])["url"] == "u"
    assert extension_for("https://x/y.MP4?oh=1", "video") == ".mp4"
    assert extension_for("https://x/y?stp=dst-jpg", "image") == ".jpg"
    assert extension_for("https://x/y.webp", "image") == ".webp"
    assert extension_for("https://x/y.gif", "video") == ".mp4"  # kind decides when the URL lies
    # Instagram names the file .heic but the stp=dst_jpg parameter makes it
    # deliver JPEG bytes; WeChat picks the save handler from the URL suffix.
    assert extension_for("https://x/y.heic?stp=dst-jpg_e35", "image") == ".jpg"


# --------------------------------------------------------------------------
# ParthDlResolver exception translation
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    "error,expected_code,expected_message",
    [
        (ValidationError("URL must be from instagram.com"), "invalid_url", "这好像不是有效的 Instagram 链接"),
        (RateLimitError("Rate limited by Instagram"), "parse_failed", "暂时解析失败，请稍后再试"),
        (NetworkError("timed out"), "timeout", "暂时解析失败，请稍后再试"),
        (NetworkError("HTTP 500: server error"), "network_error", "网络出了点问题，请重试"),
        (NetworkError("Connection reset by peer"), "network_error", "网络出了点问题，请重试"),
        # What Instagram really answers for a shortcode that no longer resolves.
        (
            NetworkError("Failed after 3 attempts: HTTP 401: Unauthorized"),
            "parse_failed",
            "暂时解析失败，请稍后再试",
        ),
        (NetworkError("HTTP 404: not found"), "parse_failed", "暂时解析失败，请稍后再试"),
        (DownloadError("Sorry, this account is private."), "private_content", "暂不支持私密内容"),
        (DownloadError("Unsupported URL format"), "invalid_url", "这好像不是有效的 Instagram 链接"),
        (
            DownloadError(
                "All extraction methods failed. The content may be private or deleted, "
                "or Instagram is serving a login wall to unauthenticated requests."
            ),
            "parse_failed",
            "暂时解析失败，请稍后再试",
        ),
        (DownloadError("All extraction methods failed."), "parse_failed", "暂时解析失败，请稍后再试"),
        (ZeroDivisionError("boom"), "parse_failed", "暂时解析失败，请稍后再试"),
    ],
)
def test_library_errors_become_user_safe_errors(error, expected_code, expected_message):
    resolver = ParthDlResolver(downloader_factory=fake_downloader(error=error))
    with pytest.raises(AppError) as excinfo:
        resolver.resolve("https://www.instagram.com/p/XyZ123/")
    assert excinfo.value.code == expected_code
    assert excinfo.value.message == expected_message
    assert "Traceback" not in excinfo.value.message


def test_successful_resolution_uses_the_canonical_url_and_shape():
    factory = fake_downloader(info=api_info(image_entry(), declared="image"))
    resolver = ParthDlResolver(downloader_factory=factory)
    media = resolver.resolve("https://www.instagram.com/p/XyZ123/")
    assert factory.last().urls == ["https://www.instagram.com/p/XyZ123/"]
    assert media.items[0].type == "image"


def test_a_non_dict_response_is_not_trusted():
    resolver = ParthDlResolver(downloader_factory=fake_downloader(info="surprise"))
    with pytest.raises(ParseFailedError):
        resolver.resolve("https://www.instagram.com/p/XyZ123/")


def test_parth_dl_public_api_is_all_we_touch():
    """Guard against accidentally patching library internals."""
    import parth_dl

    assert hasattr(parth_dl, "InstagramDownloader")
    for name in ("DownloadError", "NetworkError", "RateLimitError", "ValidationError"):
        assert name in parth_dl.__all__
