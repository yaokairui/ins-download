"""Instagram link recognition. Runs before anything touches the resolver."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from ..errors import InvalidUrlError, StoryNotSupportedError, UnsupportedKindError

INSTAGRAM_SITE_HOSTS = {"instagram.com", "instagr.am"}

# A shortcode is Instagram's base64-ish post id.
SHORTCODE_RE = re.compile(r"^[A-Za-z0-9_-]{2,15}$")

# /p/ and /tv/ are classic permalinks, /reel/ and /reels/ are Reels.
MEDIA_PATH_RE = re.compile(
    r"^/(?:p|tv|reel|reels|s)/([A-Za-z0-9_-]{2,15})(?:/|$)", re.IGNORECASE
)
STORY_PATH_RE = re.compile(
    r"^/(?:st(?:ories)?|story)/", re.IGNORECASE
)
HIGHLIGHT_PATH_RE = re.compile(r"^/[^/]+/highlights?/", re.IGNORECASE)
PROFILE_PATH_RE = re.compile(r"^/?@?([A-Za-z0-9._]{1,30})/?$")
NON_PROFILE_SEGMENTS = {
    "p", "tv", "reel", "reels", "s", "stories", "story", "explore", "accounts",
    "direct", "about", "developer", "legal", "help", "directory", "n", "embedded",
}
ALLOWED_SCHEMES = {"http", "https"}


@dataclass(frozen=True)
class InstagramLink:
    canonical_url: str
    shortcode: str
    path_kind: str


def normalize_url(raw: str | None, *, max_length: int = 2000) -> str:
    """Trim, scheme-fill and length-check a user pasted link."""
    if not raw or not isinstance(raw, str):
        raise InvalidUrlError()
    text = raw.strip()
    if re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*://", text):
        # Already a URL: use it as typed so javascript:/ftp:/evil.test never
        # gets "rescued" by the extraction below.
        if len(text.split()) != 1:
            raise InvalidUrlError()
    else:
        # iOS share sheets paste prose around the link, sometimes without a
        # scheme at all. Only an Instagram address inside that text is picked up.
        found = re.search(
            r"(?:https?://)?(?:www\.|m\.)?instag(?:ram|r)\.[a-z]{2,6}"
            r"(?:/[A-Za-z0-9._~:/?#\[\]@!$&()*+,;=%-]*)?",
            text,
        )
        if not found:
            raise InvalidUrlError()
        text = found.group(0).rstrip(".,;:!?)）】」》")
    if len(text) > max_length:
        raise InvalidUrlError()
    if not re.match(r"^[A-Za-z][A-Za-z0-9+.\-]*://", text):
        text = f"https://{text}"
    return text


def parse_instagram_url(raw: str | None, *, max_length: int = 2000) -> InstagramLink:
    """Return a canonical Instagram permalink, or raise a user-safe AppError."""
    url = normalize_url(raw, max_length=max_length)
    parsed = urlparse(url)

    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise InvalidUrlError()
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host.isdigit():
        raise InvalidUrlError()
    # instagr.am, www.instagram.com, m.instagram.com — nothing else.
    if host != "instagram.com" and not host.endswith(".instagram.com"):
        if host != "instagr.am" and not host.endswith(".instagr.am"):
            raise InvalidUrlError()
    # Credentials in the URL are a classic SSRF/redirect trick.
    if parsed.username or parsed.password or (parsed.port not in (None, 80, 443)):
        raise InvalidUrlError()

    path = parsed.path or "/"
    if STORY_PATH_RE.match(path):
        raise StoryNotSupportedError()
    if HIGHLIGHT_PATH_RE.match(path):
        raise UnsupportedKindError("当前版本暂不支持 Highlights")

    match = MEDIA_PATH_RE.match(path)
    if not match:
        if PROFILE_PATH_RE.match(path) and path.strip("/") not in NON_PROFILE_SEGMENTS:
            raise UnsupportedKindError("请复制具体的帖子或 Reels 链接，暂不支持主页链接")
        raise InvalidUrlError()
    shortcode = match.group(1)
    if not SHORTCODE_RE.match(shortcode):
        raise InvalidUrlError()

    path_kind = path.lstrip("/").split("/")[0].lower().rstrip("s") or "p"
    # instagr.am short links are not accepted by the resolver: rewrite to instagram.com.
    canonical = f"https://www.instagram.com/{'p' if path_kind == 's' else path_kind}/{shortcode}/"
    return InstagramLink(canonical_url=canonical, shortcode=shortcode, path_kind=path_kind)
