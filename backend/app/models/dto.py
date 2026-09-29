"""Pydantic request/response models for the public API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

MediaType = Literal["image", "video"]
PostType = Literal["image", "video", "carousel"]


class ParseRequest(BaseModel):
    url: str = Field(default="", max_length=4000, description="Instagram 帖子或 Reels 链接")


class MediaItem(BaseModel):
    type: MediaType
    url: str = Field(description="本服务域名下的代理下载地址，不含 Instagram 直链")
    index: int
    width: int | None = None
    height: int | None = None
    duration: float | None = None


class ParseResponse(BaseModel):
    type: PostType
    shortcode: str
    uploader: str | None = None
    title: str | None = None
    duration: float | None = None
    items: list[MediaItem] = Field(default_factory=list)


class ErrorResponse(BaseModel):
    code: str
    message: str
