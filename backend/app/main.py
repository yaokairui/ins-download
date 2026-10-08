"""FastAPI application factory.

Run it with:  uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers

``--no-proxy-headers`` is not cosmetic. By default uvicorn rewrites the client
address from the *leftmost* ``X-Forwarded-For`` entry, which is whatever the
caller typed, so leaving it off hands every stranger a fresh rate-limit budget.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .config import assert_secret_is_safe, Settings, get_settings
from .errors import AppError, InvalidUrlError, MediaFetchError, PayloadTooLargeError
from .services.rate_limit import create_rate_limiter
from .services.resolvers.factory import RESOLVER_NAME, create_resolver

logger = logging.getLogger("ins")
WEB_DIR = Path(__file__).resolve().parent / "web"


def safe_log_path(path: str) -> str:
    """Drop the media token before anything reaches the log.

    ``/media/{token}/{name}`` carries a signed Instagram address in the URL, and a
    server log full of those is a log full of things this service exists to keep
    out of other people's hands. The filename alone still says which item broke.
    """
    parts = path.split("/")
    if len(parts) == 4 and parts[1] == "media":
        return f"/media/{parts[3]}"
    return path


def configure_logging(debug: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    # Access logs would carry full media URLs; keep them off by default.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    # httpx logs one INFO line per request containing the *signed CDN URL*, which
    # is exactly the thing this service is designed to keep out of reach.
    logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    app.state.http = httpx.AsyncClient(
        timeout=httpx.Timeout(
            settings.media_total_timeout,
            connect=settings.media_connect_timeout,
            read=settings.media_read_timeout,
            # Waiting for a connection out of the pool is a *local* queue, not a
            # network stall: inheriting the 300 s request timeout here would make
            # one jammed pool look identical to one slow CDN edge for five minutes.
            pool=settings.media_connect_timeout,
        ),
        follow_redirects=False,
        limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
        transport=app.state.http_transport,
    )
    logger.info("resolver=%s ready", RESOLVER_NAME)
    try:
        yield
    finally:
        await app.state.http.aclose()


def create_app(
    settings: Settings | None = None,
    *,
    resolver=None,
    http_transport: httpx.BaseTransport | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    assert_secret_is_safe(settings)
    configure_logging(settings.debug)

    app = FastAPI(
        title="INS 下载后端",
        version="0.1.0",
        lifespan=lifespan,
        # The API is for one mini program; do not advertise it in production.
        docs_url="/docs" if settings.debug else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.debug else None,
    )
    app.state.settings = settings
    app.state.resolver = resolver or create_resolver()
    app.state.limiter = create_rate_limiter()
    app.state.http_transport = http_transport
    # Built here rather than in the lifespan: a semaphore needs no event loop at
    # construction time, and endpoints must not depend on how the app was started.
    app.state.media_slots = asyncio.Semaphore(settings.media_max_concurrent)
    app.state.parse_slots = asyncio.Semaphore(settings.parse_max_concurrent)

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Range", "Content-Type"],
        )

    @app.middleware("http")
    async def limit_body_size(request: Request, call_next):
        # A parse body is one short URL; anything bigger is a probe or a mistake,
        # and pydantic would otherwise buffer it whole before rejecting it.
        # This has to be decided from the headers alone, and it has to cover the
        # case where *no* length is declared: FastAPI reads the whole body before
        # the rate-limit dependency ever runs, so a chunked POST was the one shape
        # that got an unbounded buffer with no per-IP accounting attached.
        if request.method not in ("POST", "PUT", "PATCH"):
            return await call_next(request)
        declared = request.headers.get("content-length", "")
        err = None
        if "transfer-encoding" in request.headers or not declared.isdigit():
            err = PayloadTooLargeError(detail="body must declare content-length")
        elif int(declared) > settings.max_parse_body_bytes:
            err = PayloadTooLargeError(detail=f"content-length={declared}")
        if err is not None:
            return JSONResponse(status_code=err.status, content={"code": err.code, "message": err.message})
        return await call_next(request)

    @app.middleware("http")
    async def fresh_html(request: Request, call_next):
        # 手机（尤其微信内置浏览器）会缓存页面文件，改完之后用户看到的还是旧的。
        # 整个 /app 都走 no-cache：只有三个小文件，且没变时浏览器只会拿 304。
        # 只给 HTML 加不够——HTML 新了、app.js 还是缓存里的旧版，照样是旧行为。
        response = await call_next(request)
        if request.url.path == "/app" or request.url.path.startswith("/app/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        # The client only ever sees exc.message. The upstream reason stays here,
        # otherwise "private" and "rate limited by Instagram" look identical.
        level = logging.WARNING if exc.status >= 500 else logging.INFO
        logger.log(level, "%s %s -> %s (%s)", request.method, safe_log_path(request.url.path), exc.code, exc.detail or "-")
        return JSONResponse(status_code=exc.status, content={"code": exc.code, "message": exc.message})

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        err = InvalidUrlError(detail=str(exc.errors()[:1]))
        return JSONResponse(status_code=err.status, content={"code": err.code, "message": err.message})

    @app.exception_handler(httpx.HTTPError)
    async def httpx_handler(request: Request, exc: httpx.HTTPError) -> JSONResponse:
        logger.warning("httpx error on %s: %s", safe_log_path(request.url.path), exc)
        err = MediaFetchError(detail=type(exc).__name__)
        return JSONResponse(status_code=err.status, content={"code": err.code, "message": err.message})

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
        # Full traceback stays in the server log; the client gets one safe sentence.
        logger.exception("unhandled error on %s", safe_log_path(request.url.path))
        err = AppError()
        return JSONResponse(status_code=err.status, content={"code": err.code, "message": err.message})

    app.include_router(router)

    # 手机网页版：和小程序共用同一套接口，发给别人一个链接就能用。
    if WEB_DIR.is_dir():
        app.mount("/app", StaticFiles(directory=WEB_DIR, html=True), name="web")

        @app.get("/", include_in_schema=False)
        async def home() -> RedirectResponse:
            return RedirectResponse(url="/app/")

    return app


app = create_app()
