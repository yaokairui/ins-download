"""Acceptance cases 6 & 7 live here: non-Instagram and invalid Instagram links."""

from __future__ import annotations

import pytest

from app.errors import (
    AppError,
    InvalidUrlError,
    StoryNotSupportedError,
    UnsupportedKindError,
)
from app.utils.urls import parse_instagram_url

USER_MESSAGES = {
    "invalid_url": "这好像不是有效的 Instagram 链接",
    "unsupported_story": "当前版本暂不支持 Story",
    "unsupported_content": "当前版本暂不支持该内容",
}


def assert_supported_link(url: str, kind: str, code: str = "AbC123defXY"):
    link = parse_instagram_url(url)
    assert link.shortcode == code
    assert link.path_kind == kind
    assert link.canonical_url.startswith("https://www.instagram.com/")


@pytest.mark.parametrize(
    "url,kind",
    [
        ("https://www.instagram.com/p/AbC123defXY/", "p"),
        ("https://instagram.com/p/AbC123defXY", "p"),
        ("https://www.instagram.com/reel/AbC123defXY/", "reel"),
        ("https://www.instagram.com/reels/AbC123defXY/", "reel"),
        ("https://m.instagram.com/tv/AbC123defXY/", "tv"),
        ("https://www.instagram.com/s/AbC123defXY/", "p"),
    ],
)
def test_public_permalink_shapes(url, kind):
    assert_supported_link(url, kind)


@pytest.mark.parametrize(
    "url,kind",
    [
        # Query tracking junk and pasted prose around the link are both normal.
        ("https://www.instagram.com/reel/AbC123defXY/?igsh=ZzFhMjNk", "reel"),
        ("查看 Instagram 帖子 https://www.instagram.com/p/AbC123defXY/ 分享", "p"),
        ("  https://WWW.Instagram.COM/p/AbC123defXY/  ", "p"),
        ("www.instagram.com/p/AbC123defXY/", "p"),
    ],
)
def test_noisy_input_is_cleaned(url, kind):
    assert_supported_link(url, kind)


def test_short_domain_is_rewritten_for_the_resolver():
    link = parse_instagram_url("https://instagr.am/p/AbC123defXY/")
    assert link.canonical_url == "https://www.instagram.com/p/AbC123defXY/"


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.tiktok.com/@user/video/123", InvalidUrlError),
        ("https://youtube.com/watch?v=abcd", InvalidUrlError),
        ("https://x.com/", InvalidUrlError),
        ("", InvalidUrlError),
        (None, InvalidUrlError),
        ("   ", InvalidUrlError),
        ("not a link at all", InvalidUrlError),
        ("https://www.instagram.com/", InvalidUrlError),
        ("https://www.instagram.com/explore/tags/cat/", InvalidUrlError),
        ("https://www.instagram.com/p/", InvalidUrlError),
        ("https://www.instagram.com/p/waytoolongshortcode123/", InvalidUrlError),
        ("javascript:alert(document.cookie)", InvalidUrlError),
        ("file:///etc/passwd", InvalidUrlError),
        ("ftp://www.instagram.com/p/AbC123defXY/", InvalidUrlError),
        ("https://instagram.com.evil.test/p/AbC123defXY/", InvalidUrlError),
        ("https://evil.test/#https://www.instagram.com/x", InvalidUrlError),
        ("https://34.201.10.5/p/AbC123defXY/", InvalidUrlError),
        ("https://www.instagram.com:8443/p/AbC123defXY/", InvalidUrlError),
        ("https://user:pass@www.instagram.com/p/AbC123defXY/", InvalidUrlError),
        ("https://www.instagram.co/p/AbC123defXY/", InvalidUrlError),
        ("https://www.instagram.com/" + "a" * 3000, InvalidUrlError),
    ],
)
def test_rejected_urls(url, expected):
    with pytest.raises(expected) as excinfo:
        parse_instagram_url(url)
    assert excinfo.value.code == "invalid_url"
    assert excinfo.value.message == USER_MESSAGES["invalid_url"]


def test_story_links_get_their_own_message():
    for url in (
        "https://www.instagram.com/stories/nasa/1234567890/",
        "https://www.instagram.com/story/permalink/1234/",
    ):
        with pytest.raises(StoryNotSupportedError) as excinfo:
            parse_instagram_url(url)
        assert excinfo.value.code == "unsupported_story"
        assert excinfo.value.message == USER_MESSAGES["unsupported_story"]


def test_highlights_and_profiles_are_named_as_unsupported():
    with pytest.raises(UnsupportedKindError):
        parse_instagram_url("https://www.instagram.com/nasa/highlights/3512345678/1234/")
    with pytest.raises(UnsupportedKindError) as excinfo:
        parse_instagram_url("https://www.instagram.com/nasa/")
    assert excinfo.value.code == "unsupported_content"
    assert "帖子" in excinfo.value.message


def test_reserved_paths_are_not_mistaken_for_usernames():
    with pytest.raises(InvalidUrlError):
        parse_instagram_url("https://www.instagram.com/about/")


def test_every_rejection_is_a_safe_business_error():
    with pytest.raises(AppError) as excinfo:
        parse_instagram_url("https://evil.test/p/abc/")
    err = excinfo.value
    assert err.status == 400
    assert "Traceback" not in err.message
    assert err.detail == ""
