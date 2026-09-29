"""Business error codes and the user-facing Chinese copy they map to.

The mini program only ever renders ``AppError.message``; upstream text (Python
exceptions, Instagram responses) never reaches the client.
"""

from __future__ import annotations


class AppError(Exception):
    code = "server_error"
    message = "暂时解析失败，请稍后再试"
    status = 500

    def __init__(self, message: str | None = None, *, detail: str = ""):
        self.message = message or self.message
        self.detail = detail
        super().__init__(self.message)


class InvalidUrlError(AppError):
    code = "invalid_url"
    message = "这好像不是有效的 Instagram 链接"
    status = 400


class UnsupportedKindError(AppError):
    code = "unsupported_content"
    message = "当前版本暂不支持该内容"
    status = 400


class StoryNotSupportedError(UnsupportedKindError):
    code = "unsupported_story"
    message = "当前版本暂不支持 Story"


class PrivateContentError(AppError):
    code = "private_content"
    message = "暂不支持私密内容"
    status = 400


class ParseFailedError(AppError):
    code = "parse_failed"
    message = "暂时解析失败，请稍后再试"
    status = 400


class UpstreamNetworkError(AppError):
    code = "network_error"
    message = "网络出了点问题，请重试"
    status = 502


class ParseTimeoutError(AppError):
    code = "timeout"
    message = "暂时解析失败，请稍后再试"
    status = 504


class RateLimitedError(AppError):
    code = "rate_limited"
    message = "操作太频繁了，请稍后再试"
    status = 429


class ServiceBusyError(AppError):
    code = "busy"
    message = "同时处理的内容有点多，请过几秒再试"
    status = 503


class PayloadTooLargeError(AppError):
    code = "payload_too_large"
    message = "内容太长了，请只粘贴链接本身"
    status = 413


class TokenError(AppError):
    code = "invalid_media"
    message = "链接已失效，请重新解析"
    status = 400


class UnsafeMediaError(AppError):
    code = "unsafe_media"
    message = "暂时解析失败，请稍后再试"
    status = 400


class MediaTooLargeError(AppError):
    code = "media_too_large"
    message = "文件太大，暂时无法保存"
    status = 413


class UnsupportedMediaTypeError(AppError):
    code = "unsupported_media"
    message = "暂时解析失败，请稍后再试"
    status = 415


class MediaFetchError(AppError):
    code = "media_fetch_failed"
    message = "暂时解析失败，请稍后再试"
    status = 502
