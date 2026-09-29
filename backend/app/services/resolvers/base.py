"""Resolver contract: one place where "Instagram URL -> media list" is defined.

``ParthDlResolver`` is the only implementation in the MVP. Swapping in
Instaloader or yt-dlp later means adding a sibling class, not touching the API.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal


@dataclass
class ResolvedItem:
    type: Literal["image", "video"]
    source_url: str
    index: int
    width: int | None = None
    height: int | None = None
    duration: float | None = None


@dataclass
class ResolvedMedia:
    shortcode: str
    type: Literal["image", "video", "carousel"]
    items: list[ResolvedItem] = field(default_factory=list)
    uploader: str | None = None
    title: str | None = None
    duration: float | None = None


class InstagramResolver(ABC):
    name: str = "base"

    @abstractmethod
    def resolve(self, url: str) -> ResolvedMedia:
        """Fetch metadata for an Instagram permalink.

        Blocking: call through a worker thread. Must raise an ``AppError``
        subclass (already carrying user-safe Chinese copy) for every failure.
        """
        raise NotImplementedError
