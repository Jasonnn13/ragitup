"""What programs can do with a key. Everything here answers with JSON."""

import logging
from collections.abc import AsyncIterator, Iterator
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import State, UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from ragitup.api import service
from ragitup.api.service import ChatRequest
from ragitup.assistants import service as assistants
from ragitup.assistants import store as conversations
from ragitup.assistants.places import TooBusy
from ragitup.assistants.service import MAX_QUESTION
from ragitup.assistants.thorough import Searching
from ragitup.db import Connection, Row, generation
from ragitup.files import FilesUnavailable
from ragitup.forms import FormError
from ragitup.knowledge import service as knowledge
from ragitup.knowledge import store as documents
from ragitup.knowledge.routes import ToolsDep
from ragitup.providers import service as providers
from ragitup.providers.client import ProviderError
from ragitup.providers.store import get_default_models
from ragitup.retrieval.filters import check_filter, read_filter
from ragitup.retrieval.index import IndexUnavailable
from ragitup.retrieval.search import search, search_settings
from ragitup.web import MAX_BODY_BYTES, Db, protected
from ragitup.websearch.tavily import WebSearchError

logger = logging.getLogger(__name__)

FILES_PER_PAGE = 100
NOT_NOW = "This is not possible right now. Try again later."
UNEXPECTED = "Something unexpected went wrong. The log of the app has the details."
DELETED = "What this request needs was deleted just now."
NO_WEB = "The web could not be searched. Try again later, or ask without it."

router = APIRouter()


class SearchRequest(BaseModel):
    question: str
    # The same settings as in the test search of the dashboard, with percentages from 0 to 100.
    threshold: int = 20
    keyword_weight: int = 30
    candidates: int = 64
    top_n: int = 8
    rerank: bool = True
    # Conditions for the labels of files, like "Department = HR".
    filter: list[str] = []
    filter_missing: bool = False


def get_key(request: Request, db: Db) -> Row:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    key = service.check_key(db, token.strip()) if scheme.lower() == "bearer" else None
    if key is None:
        raise HTTPException(
            401,
            "This API key does not work. Send one in a header: Authorization: Bearer YOUR_KEY",
            {"WWW-Authenticate": "Bearer"},
        )
    # For the record of changes.
    request.state.key = key
    return key


Key = Annotated[Row, Depends(get_key)]


def get_assistant(db: Db, key: Key) -> Row:
    assistant = key["assistant_id"] and conversations.get_assistant(db, key["assistant_id"])
    if not assistant:
        raise HTTPException(403, "This key opens a knowledge base, not an assistant.")
    return assistant


def get_base(db: Db, key: Key) -> Row:
    base = key["knowledge_base_id"] and documents.get_knowledge_base(db, key["knowledge_base_id"])
    if not base:
        raise HTTPException(403, "This key opens an assistant, not a knowledge base.")
    return base


Assistant = Annotated[Row, Depends(get_assistant)]
Base = Annotated[Row, Depends(get_base)]


def get_document(db: Db, base: Base, file_id: int) -> Row:
    document = documents.get_document(db, file_id)
    if document is None or document["knowledge_base_id"] != base["id"]:
        raise HTTPException(404, "There is no file with this ID.")
    return document


async def get_question(request: Request, assistant: Assistant) -> ChatRequest:
    """Read a question, which can contain files. FastAPI would read it before checking the key."""
    size = int(request.headers.get("content-length", 0))
    if size > MAX_BODY_BYTES and not assistant["allow_files"]:
        raise HTTPException(413, f"This is too large. {assistants.NO_FILES}")
    body = await request.body()
    try:
        return await run_in_threadpool(ChatRequest.model_validate_json, body)
    except ValidationError as error:
        problems = [item | {"loc": ("body", *item["loc"])} for item in error.errors()]
        raise RequestValidationError(problems) from error


async def get_uploads(request: Request, base: Base) -> AsyncIterator[list[UploadFile]]:
    """Read uploaded files. FastAPI would store them before checking the key."""
    async with request.form() as form:
        yield [item for _, item in form.multi_items() if isinstance(item, UploadFile)]


Question = Annotated[ChatRequest, Depends(get_question)]
Document = Annotated[Row, Depends(get_document)]
Uploads = Annotated[list[UploadFile], Depends(get_uploads)]


@router.get("/models")
def list_models(assistant: Assistant) -> dict[str, Any]:
    """Some programs ask for this list to check the key."""
    model = {"id": assistant["name"], "object": "model", "created": 0, "owned_by": "ragitup"}
    return {"object": "list", "data": [model]}


@router.post("/chat/completions")
def chat(
    request: Request, db: Db, tools: ToolsDep, assistant: Assistant, body: Question
) -> Response:
    started = generation(db)
    service.check_choices(assistant, body)
    question, history = service.read_messages(body.messages)
    uploads = service.read_uploads(body.messages)

    def ask(own_db: Connection) -> Iterator[str | Row]:
        for item in assistants.ask(
            own_db,
            tools,
            started,
            assistant,
            "api",
            None,
            question,
            history=history,
            uploads=uploads,
            search_web=bool(body.web),
            thorough=bool(body.thorough),
        ):
            if not isinstance(item, Searching):
                yield item

    model = assistant["name"]
    if not body.stream:
        [message] = [item for item in ask(db) if not isinstance(item, str)]
        return JSONResponse(service.completion(db, model, message))

    def events() -> Iterator[str]:
        # The request's own connection may be closed before the last event is sent.
        with request.app.state.database.connection() as own_db:
            yield from service.completion_events(own_db, model, ask(own_db))

    waiting = events()
    # Until the first piece of text, a problem can still get a status of its own.
    first = next(waiting)
    return StreamingResponse(_to_the_end(first, waiting), media_type="text/event-stream")


def _to_the_end(first: str, events: Iterator[str]) -> Iterator[str]:
    yield first
    try:
        yield from events
    except psycopg.errors.ForeignKeyViolation:
        yield service.data(_error(404, DELETED))
    except Exception:
        logger.exception("An answer for the API stopped halfway")
        yield service.data(_error(503, NOT_NOW))


@router.post("/search")
def find_passages(db: Db, tools: ToolsDep, base: Base, body: SearchRequest) -> dict[str, Any]:
    question = body.question.strip()
    if not 0 < len(question) <= MAX_QUESTION:
        raise FormError(f"Send a question of 1 to {MAX_QUESTION:,} characters.")
    ranking_model = get_default_models(db).get("rerank") if body.rerank else None
    settings = search_settings(
        str(body.threshold),
        str(body.keyword_weight),
        str(body.candidates),
        str(body.top_n),
        ranking_model,
        read_filter(body.filter, body.filter_missing),
    )
    check_filter(db, [base["id"]], settings.files)
    models = providers.open_saved(db, tools.vault, tools.http)
    found = search(db, tools.index, models, [base["id"]], question, settings)
    return {
        "passages": [
            {
                "id": passage.chunk_id,
                "file_id": passage.document_id,
                "file": passage.document_name,
                "text": passage.text,
                "score": round(passage.score, 3),
            }
            for passage in found.passages
        ]
    }


@router.get("/files")
def list_files(db: Db, base: Base, page: Annotated[int, Query(ge=1, le=1_000_000)] = 1) -> Any:
    total = len(documents.list_document_ids(db, base["id"]))
    rows = documents.list_documents(db, base["id"], FILES_PER_PAGE, (page - 1) * FILES_PER_PAGE)
    return {
        "files": [_file(row) for row in rows],
        "page": page,
        "pages": max(1, -(-total // FILES_PER_PAGE)),
    }


@router.post("/files", status_code=201)
def add_files(request: Request, db: Db, tools: ToolsDep, base: Base, files: Uploads) -> Any:
    added, problems = [], []
    for file in files:
        try:
            added.append(knowledge.add_file(db, tools, base["id"], file.filename or "", file.file))
        except FormError as error:
            problems.append(str(error))
    if not added:
        raise FormError(" ".join(problems) or "Send at least one file as 'files'.")
    request.app.state.worker.wake()
    rows = [documents.get_document(db, document_id) for document_id in added]
    return {"files": [_file(row) for row in rows if row], "problems": problems}


@router.get("/files/{file_id}")
def show_file(document: Document) -> dict[str, Any]:
    return _file(document)


@router.delete("/files/{file_id}", status_code=204)
def delete_file(db: Db, tools: ToolsDep, document: Document) -> None:
    knowledge.delete_documents(db, tools, document["embedding_model"], [document["id"]])


def _file(document: Row) -> dict[str, Any]:
    names = ("id", "name", "size", "status")
    return {name: document[name] for name in names} | {"message": document["error"] or ""}


def _error(status: int, message: str) -> dict[str, Any]:
    kind = "invalid_request_error" if status < 500 else "server_error"
    code = "invalid_api_key" if status == 401 else None
    return {"error": {"message": message, "type": kind, "param": None, "code": code}}


def create_api(state: State) -> FastAPI:
    """Return the API as an app of its own, so its problems are never answered with a page."""
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    api.state = state
    api.include_router(router)

    @api.exception_handler(StarletteHTTPException)
    async def refused(request: Request, exc: StarletteHTTPException) -> Response:
        return JSONResponse(_error(exc.status_code, exc.detail), exc.status_code, exc.headers)

    @api.exception_handler(RequestValidationError)
    async def not_understood(request: Request, exc: RequestValidationError) -> Response:
        problem = exc.errors()[0]
        place = ".".join(str(part) for part in problem["loc"][1:]) or "The request must be JSON"
        return JSONResponse(_error(400, f"{place}: {problem['msg']}"), 400)

    @api.exception_handler(FormError)
    async def not_accepted(request: Request, exc: FormError) -> Response:
        return JSONResponse(_error(400, str(exc)), 400)

    @api.exception_handler(TooBusy)
    async def too_busy(request: Request, exc: FormError) -> Response:
        # Many programs try again by themselves after this status.
        return JSONResponse(_error(429, str(exc)), 429)

    async def unavailable(request: Request, exc: Exception) -> Response:
        # Not the provider's own words, which could repeat the question.
        logger.warning("A request to the API failed: %s", exc.args[0] if exc.args else exc)
        return JSONResponse(_error(503, NOT_NOW), 503)

    @api.exception_handler(WebSearchError)
    async def no_web(request: Request, exc: WebSearchError) -> Response:
        logger.warning("The web could not be searched: %s", exc)
        return JSONResponse(_error(503, NO_WEB), 503)

    @api.exception_handler(psycopg.errors.ForeignKeyViolation)
    async def deleted(request: Request, exc: psycopg.errors.ForeignKeyViolation) -> Response:
        return JSONResponse(_error(404, DELETED), 404)

    @api.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> Response:
        # The server logs it after this.
        return protected(request, JSONResponse(_error(500, UNEXPECTED), 500))

    for problem in (ProviderError, IndexUnavailable, FilesUnavailable, psycopg.OperationalError):
        api.add_exception_handler(problem, unavailable)
    return api
