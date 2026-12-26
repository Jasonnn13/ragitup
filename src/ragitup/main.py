from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from qdrant_client import QdrantClient

from ragitup import overview
from ragitup.accounts import routes as accounts
from ragitup.accounts.service import SignInGuard
from ragitup.assistants import routes as assistants
from ragitup.config import Config
from ragitup.crypto import open_vault
from ragitup.db import connect, migrate
from ragitup.jobs.worker import Worker
from ragitup.knowledge import routes as knowledge
from ragitup.knowledge.service import Tools, process_document
from ragitup.knowledge.store import set_status
from ragitup.providers import routes as providers
from ragitup.retrieval.index import Index
from ragitup.web import (
    PACKAGE,
    SECURITY_HEADERS,
    RedirectTo,
    body_problem,
    is_cross_site,
    templates,
)


def create_app(
    config: Config | None = None,
    transport: httpx.BaseTransport | None = None,
    index: Index | None = None,
) -> FastAPI:
    """Build the app. Tests pass a stand-in for OpenRouter and their own search index."""
    config = config or Config.from_env()
    index = index or Index(
        QdrantClient(url=config.qdrant_url, timeout=30, check_compatibility=False)
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        files = config.data_dir / "files"
        files.mkdir(parents=True, exist_ok=True)
        app.state.vault = open_vault(config.secret_key, config.data_dir)
        connection = connect(config.database_path)
        try:
            migrate(connection)
        finally:
            connection.close()
        with httpx.Client(transport=transport, timeout=60) as client:
            app.state.http = client
            tools = Tools(files, app.state.vault, client, index)
            app.state.tools = tools
            app.state.worker = Worker(
                config.database_path,
                process=lambda db, document_id: process_document(db, tools, document_id),
                report=set_status,
            )
            app.state.worker.start()
            try:
                yield
            finally:
                app.state.worker.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    app.state.sign_in_guard = SignInGuard()
    app.mount("/static", StaticFiles(directory=PACKAGE / "static"), name="static")
    app.include_router(accounts.public)
    app.include_router(accounts.private)
    app.include_router(overview.router)
    app.include_router(providers.router)
    app.include_router(knowledge.router)
    app.include_router(assistants.router)

    @app.exception_handler(RedirectTo)
    async def redirect(request: Request, exc: RedirectTo) -> Response:
        return RedirectResponse(exc.url, status_code=303)

    @app.exception_handler(404)
    async def not_found(request: Request, exc: HTTPException) -> Response:
        return templates.TemplateResponse(request, "not_found.html", status_code=404)

    @app.middleware("http")
    async def protect(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if is_cross_site(request):
            return PlainTextResponse("This request came from another website.", status_code=403)
        if problem := body_problem(request):
            status, message = problem
            return PlainTextResponse(message, status_code=status)
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        # Browsers ask whether a page or style changed, so an update never mixes old and new.
        response.headers["Cache-Control"] = "no-cache"
        return response

    # Without this, another website could point its own domain at this app (DNS rebinding).
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(config.allowed_hosts))
    return app
