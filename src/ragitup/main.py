import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager

import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from qdrant_client import QdrantClient

from ragitup import overview
from ragitup.accounts import management
from ragitup.accounts import routes as accounts
from ragitup.accounts.service import SignInGuard
from ragitup.api import pages as api_pages
from ragitup.api.routes import create_api
from ragitup.assistants import routes as assistants
from ragitup.assistants.cleaner import Cleaner
from ragitup.backup import routes as backup
from ragitup.backup.service import save_before_update
from ragitup.config import Config
from ragitup.crypto import open_vault
from ragitup.db import migrate, open_database
from ragitup.explaining import routes as explaining
from ragitup.files import Files, copy_folder
from ragitup.jobs.worker import Worker
from ragitup.knowledge import label_routes as labels
from ragitup.knowledge import routes as knowledge
from ragitup.knowledge.service import Tools, process_document
from ragitup.knowledge.store import set_status
from ragitup.providers import routes as providers
from ragitup.publishing import routes as publishing
from ragitup.publishing.bots import Bots, ChatApp
from ragitup.publishing.chat_apps import CHAT_APPS
from ragitup.publishing.service import RequestLimit, answer_in_chat_app, chosen_chats, wanted_bots
from ragitup.retrieval.index import Index
from ragitup.searching import routes as searching
from ragitup.sources import routes as sources
from ragitup.sources.store import restart_interrupted
from ragitup.sources.syncer import Syncer
from ragitup.sqlite_copy import FILE, copy_from_sqlite
from ragitup.testing import routes as testing
from ragitup.testing.tester import Tester
from ragitup.tracing import routes as tracing
from ragitup.tracing.tracer import Tracer
from ragitup.web import (
    PACKAGE,
    SECURITY_HEADERS,
    RedirectTo,
    body_problem,
    is_cross_site,
    templates,
)
from ragitup.websearch import routes as websearch

logger = logging.getLogger(__name__)


def create_app(
    config: Config | None = None,
    transport: httpx.BaseTransport | None = None,
    index: Index | None = None,
    chat_apps: Mapping[str, ChatApp] = CHAT_APPS,
) -> FastAPI:
    """Build the app. Tests pass stand-ins for other services, and their own index."""
    config = config or Config.from_env()
    index = index or Index(
        QdrantClient(url=config.qdrant_url, timeout=30, check_compatibility=False)
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config.data_dir.mkdir(parents=True, exist_ok=True)
        files = Files(config.files_url, config.files_password, config.files_prefix)
        app.state.vault = open_vault(config.secret_key, config.data_dir)
        with (
            open_database(config.database_url) as database,
            httpx.Client(transport=transport, timeout=60) as client,
        ):
            app.state.database = database
            # The database may still be starting.
            with database.connection(timeout=30) as db:
                save_before_update(db, app.state.vault, config.data_dir / "backups")
                migrate(db)
                copy_from_sqlite(db, config.data_dir / FILE)
                restart_interrupted(db, int(time.time()))
            copy_folder(files, config.data_dir / "files")
            app.state.http = client
            tracer = Tracer(app.state.vault, client)
            tools = Tools(files, app.state.vault, client, index, config.private_sites, tracer)
            app.state.tools = tools
            app.state.worker = Worker(
                database,
                process=lambda db, document_id: process_document(db, tools, document_id),
                report=set_status,
            )
            app.state.bots = Bots(
                chat_apps,
                wanted=lambda: wanted_bots(database, app.state.vault),
                answer=lambda *question: answer_in_chat_app(
                    database, tools, app.state.request_limit, *question
                ),
                chosen=lambda assistant_id: chosen_chats(database, assistant_id),
            )
            app.state.syncer = Syncer(database, tools)
            app.state.tester = Tester(database, tools)
            app.state.cleaner = Cleaner(database)
            tracer.start()
            app.state.worker.start()
            app.state.syncer.start()
            app.state.tester.start()
            app.state.cleaner.start()
            await app.state.bots.start()
            try:
                yield
            finally:
                await app.state.bots.stop()
                app.state.cleaner.stop()
                app.state.tester.stop()
                app.state.syncer.stop()
                app.state.worker.stop()
                tracer.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    app.state.sign_in_guard = SignInGuard()
    app.state.request_limit = RequestLimit()
    app.mount("/static", StaticFiles(directory=PACKAGE / "static"), name="static")
    app.include_router(accounts.public)
    app.include_router(accounts.private)
    app.include_router(management.router)
    app.include_router(overview.router)
    app.include_router(providers.router)
    app.include_router(tracing.router)
    app.include_router(websearch.router)
    app.include_router(knowledge.router)
    app.include_router(labels.router)
    app.include_router(sources.router)
    app.include_router(assistants.router)
    app.include_router(testing.router)
    app.include_router(api_pages.router)
    app.include_router(explaining.router)
    app.include_router(searching.router)
    app.include_router(backup.router)
    app.include_router(publishing.public)
    app.include_router(publishing.private)
    app.mount("/api/v1", create_api(app.state))

    @app.exception_handler(RedirectTo)
    async def redirect(request: Request, exc: RedirectTo) -> Response:
        return RedirectResponse(exc.url, status_code=303)

    @app.exception_handler(403)
    async def not_allowed(request: Request, exc: HTTPException) -> Response:
        return templates.TemplateResponse(
            request, "not_allowed.html", {"reason": exc.detail}, status_code=403
        )

    @app.exception_handler(404)
    async def not_found(request: Request, exc: HTTPException) -> Response:
        return templates.TemplateResponse(request, "not_found.html", status_code=404)

    @app.exception_handler(psycopg.OperationalError)
    async def database_unavailable(request: Request, exc: psycopg.OperationalError) -> Response:
        logger.error("The database could not be used", exc_info=exc)
        return templates.TemplateResponse(request, "unavailable.html", status_code=503)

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
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        # Browsers ask whether a page or style changed, so an update never mixes old and new.
        # Fonts are kept: checked again on each page they arrive late, and the text jumps.
        # A changed font needs a new file name.
        is_font = request.url.path.startswith("/static/fonts/") and response.status_code < 400
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if is_font else "no-cache"
        )
        return response

    # Without this, another website could point its own domain at this app (DNS rebinding).
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(config.allowed_hosts))
    return app
