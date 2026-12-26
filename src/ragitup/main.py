from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from ragitup import overview
from ragitup.accounts import routes as accounts
from ragitup.accounts.service import SignInGuard
from ragitup.config import Config
from ragitup.crypto import open_vault
from ragitup.db import connect, migrate
from ragitup.providers import routes as providers
from ragitup.web import PACKAGE, SECURITY_HEADERS, RedirectTo, is_cross_site


def create_app(
    config: Config | None = None, transport: httpx.BaseTransport | None = None
) -> FastAPI:
    """Build the app. Tests pass a transport that stands in for outside services."""
    config = config or Config.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config.data_dir.mkdir(parents=True, exist_ok=True)
        app.state.vault = open_vault(config.secret_key, config.data_dir)
        connection = connect(config.database_path)
        try:
            migrate(connection)
        finally:
            connection.close()
        with httpx.Client(transport=transport, timeout=20) as client:
            app.state.http = client
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    app.state.sign_in_guard = SignInGuard()
    app.mount("/static", StaticFiles(directory=PACKAGE / "static"), name="static")
    app.include_router(accounts.public)
    app.include_router(accounts.private)
    app.include_router(overview.router)
    app.include_router(providers.router)

    @app.exception_handler(RedirectTo)
    async def redirect(request: Request, exc: RedirectTo) -> Response:
        return RedirectResponse(exc.url, status_code=303)

    @app.middleware("http")
    async def protect(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if is_cross_site(request):
            return PlainTextResponse("This request came from another website.", status_code=403)
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    # Without this, another website could point its own domain at this app (DNS rebinding).
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(config.allowed_hosts))
    return app
