"""Small sliding-window limiter with a swappable backend.

Only the in-memory implementation exists in v1. Behind more than one worker the
counters are per-process, which is fine for a personal tool; replace
``app.state.limiter`` with a Redis-backed ``BaseRateLimiter`` if that stops
being true.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections import deque
from typing import Callable, Literal

from fastapi import Request

from ..errors import RateLimitedError
from ..config import Settings

Bucket = Literal["parse", "media"]
_LIMITS: dict[str, str] = {"parse": "parse_limit_per_min", "media": "media_limit_per_min"}
# Addresses that can only mean "a local proxy forwarded this to us".
TRUSTED_PROXY_PEERS = frozenset({"127.0.0.1", "::1", "localhost"})


class BaseRateLimiter(ABC):
    @abstractmethod
    def allow(self, key: str, limit: int, window: int = 60) -> bool:
        """Return True when this call fits inside the window."""


class InMemoryRateLimiter(BaseRateLimiter):
    def __init__(self, max_keys: int = 10_000):
        # A plain dict, not a defaultdict: implicit bucket creation would let any
        # future ``self._hits[key]`` read slip past the cap below.
        self._hits: dict[str, deque[float]] = {}
        self._max_keys = max_keys

    def allow(self, key: str, limit: int, window: int = 60) -> bool:
        if limit <= 0:
            # A zero or negative limit means "block". Failing open here would let
            # one typo in .env remove the only abuse gate on a public endpoint.
            return False
        now = time.monotonic()
        bucket = self._hits.get(key)
        if bucket is None:
            if len(self._hits) >= self._max_keys:
                self._sweep(now, window)
            if len(self._hits) >= self._max_keys:
                # Still full of live keys: someone is minting a bucket per
                # request. Drop the least recently used so the map stays capped.
                self._hits.pop(next(iter(self._hits)), None)
            bucket = self._hits[key] = deque()
        else:
            self._hits.pop(key)
            self._hits[key] = bucket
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
    """Who to count against.

    The rule is about *where the connection came from*, not about which header
    looks nicest:

    * A direct connection (a phone on the LAN) already knows the real peer, so
      every forwarding header the caller added is noise and gets ignored.
    * Only our own tunnel can reach us on loopback, and there ``cf-connecting-ip``
      is the address Cloudflare wrote itself — the visitor cannot forge it, and it
      is not present at all on a request that never passed through Cloudflare.
    * Loopback without that header gets one shared bucket. ``X-Forwarded-For`` is
      deliberately not consulted: its leftmost hop is attacker text, and the only
      proxy this personal tool has ever sat behind is the one that sets
      ``cf-connecting-ip``. ``TRUST_PROXY_HEADERS`` exists to recover the https
      scheme, and stops short of deciding who a caller is.

    Start uvicorn with ``--no-proxy-headers``: by default it rewrites the socket
    peer from that leftmost hop, which would make the first branch believe
    anything a caller sent.
    """
    peer = request.client.host if request.client else "unknown"
    if peer not in TRUSTED_PROXY_PEERS:
        return peer
    connecting = request.headers.get("cf-connecting-ip", "").strip()
    return connecting[:64] if connecting else "local-proxy"


def enforce(bucket: Bucket) -> Callable:
    async def dependency(request: Request) -> None:
        settings: Settings = request.app.state.settings
        if not settings.rate_limit_enabled:
            return
        limit = int(getattr(settings, _LIMITS[bucket]))
        key = f"{bucket}:{client_ip(request)}"
        if not request.app.state.limiter.allow(key, limit):
            raise RateLimitedError(detail=f"{bucket} limit {limit}/60s")
        if bucket == "parse":
            # One shared budget on top of the per-visitor one: Instagram throttles
            # the machine, not the person, so twenty a minute from each of several
            # strangers is one blocked home IP for the owner and the colleague.
            total = settings.parse_limit_total_per_min
            if not request.app.state.limiter.allow("parse:total", total):
                raise RateLimitedError(detail=f"parse shared budget {total}/60s")

    return dependency
