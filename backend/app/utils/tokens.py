"""Stateless, HMAC signed media tokens.

The mini program must never see the Instagram CDN URL: it is long, it expires,
and accepting a caller supplied URL in the proxy would be a plain SSRF. So the
resolver's URL goes into a signed blob that the proxy is willing to unwrap.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from ..errors import TokenError

SEP = "."


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(secret: str, body: str) -> str:
    return _b64encode(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())


def issue_token(payload: dict, secret: str, ttl: int) -> str:
    now = int(time.time())
    body = _b64encode(json.dumps({**payload, "iat": now, "exp": now + ttl}, sort_keys=True).encode())
    return f"{body}{SEP}{_sign(secret, body)}"


def verify_token(token: str, secret: str) -> dict:
    """Return the payload, or raise TokenError for anything we did not sign."""
    if not token or SEP not in token:
        raise TokenError()
    body, _, signature = token.rpartition(SEP)
    if not body or not signature:
        raise TokenError()
    try:
        expected = _sign(secret, body)
        if not hmac.compare_digest(expected, signature):
            raise TokenError()
        payload = json.loads(_b64decode(body))
    except TokenError:
        raise
    except Exception:
        raise TokenError()
    if not isinstance(payload, dict):
        raise TokenError()
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or exp < time.time():
        raise TokenError("链接已失效，请重新解析")
    return payload
