"""Which resolver powers the MVP. One line to change when that stops being true."""

from __future__ import annotations

from .parthdl import ParthDlResolver

# Instaloader (GPL-3.0) and yt-dlp were deliberately left out of v1: the brief
# is a single happy path, and adding them here would be the only thing they fit.
RESOLVER_NAME = "parth-dl"


def create_resolver() -> ParthDlResolver:
    if RESOLVER_NAME != "parth-dl":
        raise RuntimeError(f"resolver '{RESOLVER_NAME}' is not implemented in this build")
    return ParthDlResolver()
