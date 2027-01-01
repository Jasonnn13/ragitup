from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from typing import Annotated, Any, BinaryIO, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response, StreamingResponse
from starlette.datastructures import UploadFile

from ragitup.accounts.routes import SignedIn, require_account
from ragitup.assistants import attachments, comparing, excerpts, prompts, service, store
from ragitup.assistants.answering import answer_model
from ragitup.assistants.quoting import quote
from ragitup.assistants.service import AssistantForm
from ragitup.assistants.streaming import answer_lines, compared_lines
from ragitup.db import Connection, Row, generation
from ragitup.forms import ChangedMeanwhile, FormError
from ragitup.knowledge.filter_form import FilterForm, filter_context
from ragitup.knowledge.routes import ToolsDep
from ragitup.knowledge.service import Tools
from ragitup.knowledge.store import list_knowledge_bases
from ragitup.providers import service as providers
from ragitup.providers.client import ProviderError
from ragitup.providers.store import get_default_models, model_label
from ragitup.sharing import opened, owned_by
from ragitup.web import MAX_BODY_BYTES, Db, templates
from ragitup.websearch.store import get_key
from ragitup.websearch.tavily import site

PAGE_SIZE = 50
CHANNELS = {
    "dashboard": "Test chat",
    "web": "Web page",
    "discord": "Discord",
    "telegram": "Telegram",
    "api": "API",
}

templates.env.filters["split_citations"] = prompts.split_citations
templates.env.filters["quote"] = quote
templates.env.filters["site"] = site
templates.env.globals["attachments"] = attachments
templates.env.globals["excerpts"] = excerpts

router = APIRouter(prefix="/assistants", dependencies=[Depends(require_account)])


def get_assistant(db: Db, account: SignedIn, assistant_id: int) -> Row:
    return opened(store.get_assistant(db, assistant_id), account)


@dataclass(frozen=True)
class Question:
    text: str
    conversation: str
    user: str
    preview: bool
    uploads: list[attachments.Upload]
    web: bool
    thorough: bool


@asynccontextmanager
async def read_question(request: Request, assistant: Row) -> AsyncIterator[Question]:
    """Read a question with its files, which are deleted afterwards.

    FastAPI would store the files before checking whether the assistant accepts any.
    """
    size = int(request.headers.get("content-length", 0))
    if size > MAX_BODY_BYTES and not assistant["allow_files"]:
        raise HTTPException(413)
    async with request.form() as form:
        fields = {name: value for name, value in form.items() if isinstance(value, str)}
        yield Question(
            fields.get("question", ""),
            fields.get("conversation", ""),
            fields.get("user", ""),
            fields.get("preview") == "1",
            [
                attachments.Upload(item.filename, item.size or 0, partial(_content, item))
                for item in form.getlist("files")
                # Without a chosen file, browsers send an empty one without a name.
                if isinstance(item, UploadFile) and item.filename
            ],
            fields.get("web") == "1",
            fields.get("thorough") == "1",
        )


def _content(item: UploadFile) -> BinaryIO:
    return item.file


async def get_question(
    request: Request, assistant: Annotated[Row, Depends(get_assistant)]
) -> AsyncIterator[Question]:
    async with read_question(request, assistant) as question:
        yield question


Assistant = Annotated[Row, Depends(get_assistant)]
Settings = Annotated[AssistantForm, Form()]
Rating = Annotated[Literal["-1", "0", "1"], Form()]


@router.get("")
def show_assistants(request: Request, db: Db, account: SignedIn) -> Response:
    context = {
        "assistants": store.list_assistants(db, account["id"]),
        "models_chosen": "llm" in get_default_models(db),
        "bases": list_knowledge_bases(db, account["id"]),
    }
    return templates.TemplateResponse(request, "assistants.html", context)


@router.get("/new")
def show_new(request: Request, db: Db, tools: ToolsDep) -> Response:
    return _settings_page(request, db, tools, service.NEW)


@router.post("/new")
def create(
    request: Request, db: Db, tools: ToolsDep, account: SignedIn, form: Settings
) -> Response:
    try:
        assistant_id = service.save(db, tools, account, None, form)
    except (FormError, ProviderError) as error:
        return _settings_page(request, db, tools, form, error=str(error))
    return RedirectResponse(f"/assistants/{assistant_id}", status_code=303)


@router.get("/{assistant_id}")
def show_chat(request: Request, db: Db, assistant: Assistant, conversation: str = "") -> Response:
    opened = _conversation(db, assistant, conversation)
    messages = store.list_messages(db, opened["id"]) if opened else []
    context = {
        "assistant": assistant,
        "conversation": conversation,
        "read_only": opened is not None and opened["channel"] != "dashboard",
        "exchanges": [(message, store.list_citations(db, message["id"])) for message in messages],
        "max_question": service.MAX_QUESTION,
    }
    return templates.TemplateResponse(request, "chat.html", context)


@router.post("/{assistant_id}/chat")
def chat(
    request: Request,
    db: Db,
    tools: ToolsDep,
    assistant: Assistant,
    question: Annotated[Question, Depends(get_question)],
) -> Response:
    started = generation(db)
    opened = _conversation(db, assistant, question.conversation)
    if opened and opened["channel"] != "dashboard":
        raise HTTPException(404)
    conversation_id = opened["id"] if opened else None
    lines = answer_lines(
        request.app.state.database,
        lambda own_db: service.ask(
            own_db,
            tools,
            started,
            assistant,
            "dashboard",
            conversation_id,
            question.text,
            uploads=question.uploads,
            search_web=question.web,
            thorough=question.thorough,
        ),
        public=question.preview,
    )
    return StreamingResponse(lines, media_type="application/x-ndjson")


@router.get("/{assistant_id}/compare")
def show_compare(request: Request, db: Db, tools: ToolsDep, assistant: Assistant) -> Response:
    context: dict[str, Any] = {
        "assistant": assistant,
        "models": [],
        "max_models": comparing.MAX_MODELS,
        "max_question": service.MAX_QUESTION,
    }
    try:
        context["used"] = answer_model(db, assistant)
        context["used_label"] = model_label(db, context["used"])
        models, context["problems"] = providers.open_saved(db, tools.vault, tools.http).offered()
        context["models"] = models["llm"]
    except ProviderError as error:
        context["problems"] = [str(error)]
    return templates.TemplateResponse(request, "compare.html", context)


@router.post("/{assistant_id}/compare")
def compare(
    request: Request,
    tools: ToolsDep,
    assistant: Assistant,
    question: Annotated[str, Form()] = "",
    model: Annotated[list[str], Form()] = [],  # noqa: B006
) -> Response:
    lines = compared_lines(
        request.app.state.database,
        assistant,
        lambda own_db: comparing.compare(own_db, tools, assistant, question, model),
    )
    return StreamingResponse(lines, media_type="application/x-ndjson")


@router.post("/{assistant_id}/model")
def use_model(
    db: Db, tools: ToolsDep, assistant: Assistant, model: Annotated[str, Form()] = ""
) -> Response:
    try:
        service.use_model(db, tools, assistant["id"], model)
    except ProviderError as error:
        return PlainTextResponse(str(error), status_code=400)
    return Response(status_code=204)


@router.post("/{assistant_id}/chat/rating")
def rate(
    db: Db,
    assistant: Assistant,
    message: Annotated[int, Form()],
    rating: Rating,
    conversation: Annotated[str, Form()] = "",
) -> Response:
    return save_rating(db, assistant["id"], "dashboard", conversation, message, rating)


@router.post("/{assistant_id}/chat/delete")
def delete_conversation(
    db: Db, assistant: Assistant, conversation: Annotated[str, Form()] = ""
) -> Response:
    opened = _conversation(db, assistant, conversation)
    if opened is None:
        raise HTTPException(404)
    store.delete_conversation(db, opened["id"])
    return RedirectResponse(f"/assistants/{assistant['id']}/questions", status_code=303)


@router.post("/{assistant_id}/questions/delete")
def delete_all_conversations(db: Db, assistant: Assistant) -> Response:
    store.delete_all_conversations(db, assistant["id"])
    return RedirectResponse(f"/assistants/{assistant['id']}/questions", status_code=303)


@router.post("/{assistant_id}/questions/keep")
def save_keep_days(
    request: Request, db: Db, assistant: Assistant, days: Annotated[str, Form()] = ""
) -> Response:
    try:
        service.save_keep_days(db, assistant["id"], days)
    except FormError as error:
        return _questions_page(request, db, assistant | {"keep_days": days}, error=str(error))
    request.app.state.cleaner.wake()
    return RedirectResponse(f"/assistants/{assistant['id']}/questions", status_code=303)


@router.get("/{assistant_id}/questions")
def show_questions(
    request: Request,
    db: Db,
    assistant: Assistant,
    unanswered: bool = False,
    disliked: bool = False,
    page: int = 1,
) -> Response:
    return _questions_page(request, db, assistant, unanswered, disliked, page)


@router.get("/{assistant_id}/settings")
def show_settings(
    request: Request, db: Db, tools: ToolsDep, assistant: Assistant, saved: bool = False
) -> Response:
    form = service.form_of(db, assistant)
    context = {
        "assistant": assistant,
        "saved": saved,
        "filter_problem": service.filter_problem(db, assistant),
    }
    return _settings_page(request, db, tools, form, **context)


@router.post("/{assistant_id}/settings")
def save_settings(
    request: Request,
    db: Db,
    tools: ToolsDep,
    account: SignedIn,
    assistant: Assistant,
    form: Settings,
) -> Response:
    try:
        service.save(db, tools, account, assistant, form)
    except (FormError, ProviderError) as error:
        if isinstance(error, ChangedMeanwhile):
            form.version = assistant["version"]  # Saving again replaces them knowingly.
        return _settings_page(request, db, tools, form, assistant=assistant, error=str(error))
    return RedirectResponse(f"/assistants/{assistant['id']}/settings?saved=1", status_code=303)


@router.post("/{assistant_id}/delete")
def delete(request: Request, db: Db, account: SignedIn, assistant: Assistant) -> Response:
    owned_by(assistant, account)
    store.delete_assistant(db, assistant["id"])
    request.app.state.bots.refresh()
    return RedirectResponse("/assistants", status_code=303)


def save_rating(
    db: Connection,
    assistant_id: int,
    channel: str,
    token: str,
    message_id: int,
    rating: str,
) -> Response:
    """Rate an answer. Only someone who knows the conversation's token can do that."""
    opened = store.find_conversation(db, assistant_id, token)
    if opened is None or opened["channel"] != channel:
        raise HTTPException(404)
    if not store.rate_message(db, opened["id"], message_id, int(rating)):
        raise HTTPException(404)
    return Response(status_code=204)


def _conversation(db: Connection, assistant: Row, token: str) -> Row | None:
    """Return the conversation with this token, or None for a new one."""
    if not token:
        return None
    conversation = store.find_conversation(db, assistant["id"], token)
    if conversation is None:
        raise HTTPException(404)
    return conversation


def _questions_page(
    request: Request,
    db: Connection,
    assistant: Row,
    unanswered: bool = False,
    disliked: bool = False,
    page: int = 1,
    error: str = "",
) -> Response:
    page = min(max(page, 1), 1_000_000)
    questions, total = store.list_questions(
        db, assistant["id"], unanswered, disliked, PAGE_SIZE, (page - 1) * PAGE_SIZE
    )
    context = {
        "assistant": assistant,
        "error": error,
        "questions": questions,
        "unanswered": unanswered,
        "disliked": disliked,
        "channels": CHANNELS,
        "page": page,
        "pages": max(1, -(-total // PAGE_SIZE)),
    }
    status = 400 if error else 200
    return templates.TemplateResponse(request, "questions.html", context, status_code=status)


def _settings_page(
    request: Request, db: Connection, tools: Tools, form: AssistantForm, **context: Any
) -> Response:
    defaults = get_default_models(db)
    files = FilterForm(form.filter_label, form.filter_test, form.filter_value, form.filter_missing)
    context |= filter_context(db, request.state.account["id"], files)
    context |= {
        "form": form,
        "bases": list_knowledge_bases(db, request.state.account["id"]),
        "defaults": {name: model_label(db, model) for name, model in defaults.items()},
        "chosen": {
            name: model_label(db, getattr(form, name))
            for name in ("llm", "rerank_model", "filter_model", "picture_model")
        },
        "models": {"llm": [], "rerank": [], "picture": []},
        "web_connected": get_key(db) is not None,
        "searches": service.SEARCHES,
    }
    # Everything except the choice of model still works after a problem.
    try:
        models = providers.open_saved(db, tools.vault, tools.http)
        context["models"], context["models_problems"] = models.offered()
    except ProviderError as error:
        context["models_problems"] = [str(error)]
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(
        request, "assistant_settings.html", context, status_code=status
    )
