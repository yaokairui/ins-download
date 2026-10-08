"""Runtime configuration read from the environment (and a local .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# The .env has always lived next to the `app` package, i.e. in backend/.
# parents[2] pointed at the repo root instead, so the file was silently ignored
# and a service exposed to the internet kept signing with the dev default below.
DEFAULT_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"

DEV_SECRET = "dev-only-insecure-secret"
MIN_SECRET_LENGTH = 32


def load_dotenv(path: Path | str | None = None) -> None:
    """Load KEY=VALUE pairs into os.environ without overriding real env vars."""
    env_path = Path(path or DEFAULT_ENV_PATH)
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    secret_key: str
    public_base_url: str
    parse_timeout: int
    media_connect_timeout: float
    media_read_timeout: float
    media_total_timeout: int
    max_media_bytes: int
    token_ttl: int
    rate_limit_enabled: bool
    parse_limit_per_min: int
    media_limit_per_min: int
    max_input_url_length: int
    media_max_concurrent: int
    media_queue_wait: int
    parse_max_concurrent: int
    parse_limit_total_per_min: int
    max_parse_body_bytes: int
    image_lite_enabled: bool
    image_lite_max_edge: int
    image_lite_quality: int
    cors_origins: tuple[str, ...]
    trust_proxy_headers: bool
    debug: bool


def get_settings() -> Settings:
    load_dotenv()
    origins = tuple(
        o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()
    )
    return Settings(
        secret_key=os.getenv("SECRET_KEY", "").strip() or "dev-only-insecure-secret",
        public_base_url=os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/"),
        parse_timeout=_int("PARSE_TIMEOUT", 25),
        media_connect_timeout=float(os.getenv("MEDIA_CONNECT_TIMEOUT", "10")),
        media_read_timeout=float(os.getenv("MEDIA_READ_TIMEOUT", "30")),
        media_total_timeout=_int("MEDIA_TOTAL_TIMEOUT", 300),
        max_media_bytes=_int("MAX_MEDIA_BYTES", 120 * 1024 * 1024),
        token_ttl=_int("MEDIA_TOKEN_TTL", 1800),
        rate_limit_enabled=os.getenv("RATE_LIMIT_ENABLED", "true").lower() != "false",
        parse_limit_per_min=_int("RATE_LIMIT_PARSE_PER_MIN", 20),
        media_limit_per_min=_int("RATE_LIMIT_MEDIA_PER_MIN", 300),
        max_input_url_length=_int("MAX_INPUT_URL_LENGTH", 2000),
        # Each slot holds one whole file in memory until it has been sent, so
        # this number times MAX_MEDIA_BYTES is the worst-case memory: 4 x 120MB
        # is already ~480MB, which is more than two people downloading at once
        # needs and small enough that a stranger cannot OOM the machine.
        media_max_concurrent=_int("MEDIA_MAX_CONCURRENT", 4),
        # How long a phone may wait behind those slots before being told the
        # server is busy. Waiting quietly is fine; spinning forever is not.
        media_queue_wait=_int("MEDIA_QUEUE_WAIT", 20),
        # parth-dl blocks on urllib, so each parse holds a worker thread even
        # after its deadline; without a cap one caller can starve the whole app.
        parse_max_concurrent=_int("PARSE_MAX_CONCURRENT", 2),
        # Instagram counts our hits by this machine's single source IP, not by
        # whoever clicked, so per-visitor limits alone can still get the owner
        # blocked for everyone.
        parse_limit_total_per_min=_int("RATE_LIMIT_PARSE_TOTAL_PER_MIN", 30),
        max_parse_body_bytes=_int("MAX_PARSE_BODY_BYTES", 8192),
        # 网页版 ?lite=1 的重编码档位；隧道只有 ~20KB/s，原图动辄 1.8MB。
        image_lite_enabled=os.getenv("IMAGE_LITE_ENABLED", "true").lower() != "false",
        image_lite_max_edge=_int("IMAGE_LITE_MAX_EDGE", 1080),
        image_lite_quality=_int("IMAGE_LITE_QUALITY", 82),
        cors_origins=origins,
        trust_proxy_headers=os.getenv("TRUST_PROXY_HEADERS", "false").lower() == "true",
        debug=os.getenv("DEBUG", "false").lower() == "true",
    )


def assert_secret_is_safe(settings: Settings) -> None:
    """Refuse to start a reachable service with a key that ships in the source."""
    if settings.debug:
        return
    if settings.secret_key == DEV_SECRET or len(settings.secret_key) < MIN_SECRET_LENGTH:
        raise RuntimeError(
            "SECRET_KEY 仍是源码里的默认值或太短（至少 "
            f"{MIN_SECRET_LENGTH} 字符）。这个后端会通过隧道被公网访问，token 密钥一旦公开，"
            "任何人都能伪造出永不过期的下载地址。请在 backend/.env 里设置一个随机值"
            "（.env.example 附了生成命令）；只想本地调试可以先设 DEBUG=true 跳过这项检查。"
        )
