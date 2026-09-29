"""Small sliding-window limiter with a swappable backend.

Only the in-memory implementation exists in v1. Behind more than one worker the
counters are per-process, which is fine for a personal tool; replace
``app.state.limiter`` with a Redis-backed ``BaseRateLimiter`` if that stops
being true.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections import defaultdict, deque
from typing import Callable, Literal

from fastapi import Request

from ..errors import RateLimitedError
from ..config import Settings

Bucket = Literal["parse", "media"]
_LIMITS: dict[str, str] = {"parse": "parse_limit_per_min", "media": "media_limit_per_min"}


class BaseRateLimiter(ABC):
    @abstractmethod
    def allow(self, key: str, limit: int, window: int = 60) -> bool:
        """Return True when this call fits inside the window."""


class InMemoryRateLimiter(BaseRateLimiter):
    def __init__(self, max_keys: int = 10_000):
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._max_keys = max_keys

    def allow(self, key: str, limit: int, window: int = 60) -> bool:
        if limit <= 0:
            return True
        now = time.monotonic()
        if len(self._hits) > self._max_keys:
            self._sweep(now, window)
        bucket = self._hits[key]
        while bucket and now - bucket[0] > window:
            bucket.popleft()
        if len(bucket) >= limit:
            return False
        bucket.append(now)
        return True

    def _sweep(self, now: float, window: int) -> None:
        for stale in [k for k, v in self._hits.items() if not v or now - v[-1] > window]:
            self._hits.pop(stale, None)


def create_rate_limiter() -> BaseRateLimiter:
    return InMemoryRateLimiter()


def client_ip(request: Request) -> str:
    """Peer address, or the leftmost forwarded hop when a reverse proxy is trusted."""
    settings: Settings = request.app.state.settings
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else "unknown"


def enforce(bucket: Bucket) -> Callable:
    async def dependency(request: Request) -> None:
        settings: Settings = request.app.state.settings
        if not settings.rate_limit_enabled:
            return
        limit = int(getattr(settings, _LIMITS[bucket]))
        key = f"{bucket}:{client_ip(request)}"
        if not request.app.state.limiter.allow(key, limit):
            raise RateLimitedError(detail=f"{bucket} limit {limit}/60s")

    return dependency
