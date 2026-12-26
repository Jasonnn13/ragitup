import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response, StreamingResponse

from ragitup.accounts.routes import require_account
from ragitup.assistants import prompts, service, store
from ragitup.assistants.service import AssistantForm
from ragitup.assistants.streaming import answer_lines
from ragitup.forms import FormError
from ragitup.knowledge.routes import ToolsDep
from ragitup.knowledge.service import Tools
from ragitup.knowledge.store import list_knowledge_bases
from ragitup.providers import service as providers
from ragitup.providers.client import ProviderError
from ragitup.providers.store import get_default_models, model_label
from ragitup.web import Db, templates

PAGE_SIZE = 50
CHANNELS = {"dashboard": "Test chat", "web": "Web page", "discord": "Discord"}

templates.env.filters["split_citations"] = prompts.split_citations

router = APIRouter(prefix="/assistants", dependencies=[Depends(require_account)])


def get_assistant(db: Db, assistant_id: int) -> sqlite3.Row:
    assistant = store.get_assistant(db, assistant_id)
    if assistant is None:
        raise HTTPException(404)
    return assistant


Assistant = Annotated[sqlite3.Row, Depends(get_assistant)]
Settings = Annotated[AssistantForm, Form()]
Rating = Annotated[Literal["-1", "0", "1"], Form()]


@router.get("")
def show_assistants(request: Request, db: Db) -> Response:
    context = {
        "assistants": store.list_assistants(db),
        "ready": "llm" in get_default_models(db) and bool(list_knowledge_bases(db)),
    }
    return templates.TemplateResponse(request, "assistants.html", context)


@router.get("/new")
def show_new(request: Request, db: Db, tools: ToolsDep) -> Response:
    return _settings_page(request, db, tools, service.NEW)


@router.post("/new")
def create(request: Request, db: Db, tools: ToolsDep, form: Settings) -> Response:
    try:
        assistant_id = service.save(db, tools, None, form)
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
    question: Annotated[str, Form()] = "",
    conversation: Annotated[str, Form()] = "",
    preview: Annotated[bool, Form()] = False,
) -> Response:
    opened = _conversation(db, assistant, conversation)
    if opened and opened["channel"] != "dashboard":
        raise HTTPException(404)
    conversation_id = opened["id"] if opened else None
    lines = answer_lines(
        request.app.state.config.database_path,
        lambda own_db: service.ask(
            own_db, tools, assistant, "dashboard", conversation_id, question
        ),
        public=preview,
    )
    return StreamingResponse(lines, media_type="application/x-ndjson")


@router.post("/{assistant_id}/chat/rating")
def rate(
    db: Db,
    assistant: Assistant,
    message: Annotated[int, Form()],
    rating: Rating,
    conversation: Annotated[str, Form()] = "",
) -> Response:
    return save_rating(db, assistant["id"], "dashboard", conversation, message, rating)


@router.get("/{assistant_id}/questions")
def show_questions(
    request: Request,
    db: Db,
    assistant: Assistant,
    unanswered: bool = False,
    disliked: bool = False,
    page: int = 1,
) -> Response:
    page = min(max(page, 1), 1_000_000)
    questions, total = store.list_questions(
        db, assistant["id"], unanswered, disliked, PAGE_SIZE, (page - 1) * PAGE_SIZE
    )
    context = {
        "assistant": assistant,
        "questions": questions,
        "unanswered": unanswered,
        "disliked": disliked,
        "channels": CHANNELS,
        "page": page,
        "pages": max(1, -(-total // PAGE_SIZE)),
    }
    return templates.TemplateResponse(request, "questions.html", context)


@router.get("/{assistant_id}/settings")
def show_settings(
    request: Request, db: Db, tools: ToolsDep, assistant: Assistant, saved: bool = False
) -> Response:
    form = service.form_of(db, assistant)
    return _settings_page(request, db, tools, form, assistant=assistant, saved=saved)


@router.post("/{assistant_id}/settings")
def save_settings(
    request: Request, db: Db, tools: ToolsDep, assistant: Assistant, form: Settings
) -> Response:
    try:
        service.save(db, tools, assistant, form)
    except (FormError, ProviderError) as error:
        return _settings_page(request, db, tools, form, assistant=assistant, error=str(error))
    return RedirectResponse(f"/assistants/{assistant['id']}/settings?saved=1", status_code=303)


@router.post("/{assistant_id}/delete")
def delete(request: Request, db: Db, assistant: Assistant) -> Response:
    store.delete_assistant(db, assistant["id"])
    request.app.state.bots.refresh()
    return RedirectResponse("/assistants", status_code=303)


def save_rating(
    db: sqlite3.Connection,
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


def _conversation(db: sqlite3.Connection, assistant: sqlite3.Row, token: str) -> sqlite3.Row | None:
    """Return the conversation with this token, or None for a new one."""
    if not token:
        return None
    conversation = store.find_conversation(db, assistant["id"], token)
    if conversation is None:
        raise HTTPException(404)
    return conversation


def _settings_page(
    request: Request, db: sqlite3.Connection, tools: Tools, form: AssistantForm, **context: Any
) -> Response:
    defaults = get_default_models(db)
    context |= {
        "form": form,
        "bases": list_knowledge_bases(db),
        "defaults": {name: model_label(db, model) for name, model in defaults.items()},
        "chosen": {name: model_label(db, getattr(form, name)) for name in ("llm", "rerank_model")},
        "models": {"llm": [], "rerank": []},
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
