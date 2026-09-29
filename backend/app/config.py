"""Runtime configuration read from the environment (and a local .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def load_dotenv(path: Path | str | None = None) -> None:
    """Load KEY=VALUE pairs into os.environ without overriding real env vars."""
    env_path = Path(path or Path(__file__).resolve().parents[2] / ".env")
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
        media_max_concurrent=_int("MEDIA_MAX_CONCURRENT", 8),
        cors_origins=origins,
        trust_proxy_headers=os.getenv("TRUST_PROXY_HEADERS", "false").lower() == "true",
        debug=os.getenv("DEBUG", "false").lower() == "true",
    )
