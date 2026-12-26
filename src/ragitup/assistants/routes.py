import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response, StreamingResponse

from ragitup.accounts.routes import require_account
from ragitup.assistants import prompts, service, store
from ragitup.assistants.service import AssistantForm
from ragitup.db import connect
from ragitup.forms import FormError
from ragitup.knowledge.routes import ToolsDep
from ragitup.knowledge.service import Tools
from ragitup.knowledge.store import list_knowledge_bases
from ragitup.providers import service as providers
from ragitup.providers.openrouter import ProviderError
from ragitup.providers.store import get_default_models
from ragitup.retrieval.index import IndexUnavailable
from ragitup.web import Db, templates

logger = logging.getLogger(__name__)
templates.env.filters["split_citations"] = prompts.split_citations

router = APIRouter(prefix="/assistants", dependencies=[Depends(require_account)])


def get_assistant(db: Db, assistant_id: int) -> sqlite3.Row:
    assistant = store.get_assistant(db, assistant_id)
    if assistant is None:
        raise HTTPException(404)
    return assistant


Assistant = Annotated[sqlite3.Row, Depends(get_assistant)]
Settings = Annotated[AssistantForm, Form()]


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
def show_chat(
    request: Request, db: Db, assistant: Assistant, conversation: int | None = None
) -> Response:
    if conversation and not store.conversation_exists(db, assistant["id"], conversation):
        raise HTTPException(404)
    messages = store.list_messages(db, conversation) if conversation else []
    context = {
        "assistant": assistant,
        "conversation": conversation,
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
    conversation: Annotated[int | None, Form()] = None,
) -> Response:
    if conversation and not store.conversation_exists(db, assistant["id"], conversation):
        raise HTTPException(404)
    lines = _answer_lines(request, tools, assistant, conversation, question)
    return StreamingResponse(lines, media_type="application/x-ndjson")


@router.get("/{assistant_id}/conversations")
def show_conversations(request: Request, db: Db, assistant: Assistant) -> Response:
    context = {
        "assistant": assistant,
        "conversations": store.list_conversations(db, assistant["id"]),
    }
    return templates.TemplateResponse(request, "conversations.html", context)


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
def delete(db: Db, assistant: Assistant) -> Response:
    store.delete_assistant(db, assistant["id"])
    return RedirectResponse("/assistants", status_code=303)


def _answer_lines(
    request: Request,
    tools: Tools,
    assistant: sqlite3.Row,
    conversation_id: int | None,
    question: str,
) -> Iterator[str]:
    """Yield one JSON object per line: pieces of text, then the finished answer or an error."""
    # The request's own connection may be closed before the last line is sent.
    with closing(connect(request.app.state.config.database_path)) as db:
        try:
            for item in service.ask(db, tools, assistant, conversation_id, question):
                if isinstance(item, str):
                    yield _line(text=item)
                else:
                    context = {"message": item, "sources": store.list_citations(db, item["id"])}
                    html = templates.get_template("exchange.html").render(context)
                    yield _line(html=html, conversation=item["conversation_id"])
        except (FormError, ProviderError, IndexUnavailable) as error:
            yield _line(error=str(error))
        except Exception:
            logger.exception("Assistant %s could not answer", assistant["id"])
            yield _line(error="Something unexpected went wrong. See the app's log.")


def _line(**values: str | int) -> str:
    return json.dumps(values) + "\n"


def _settings_page(
    request: Request, db: sqlite3.Connection, tools: Tools, form: AssistantForm, **context: Any
) -> Response:
    context |= {
        "form": form,
        "bases": list_knowledge_bases(db),
        "defaults": get_default_models(db),
        "models": {"llm": [], "rerank": []},
    }
    try:
        client = providers.open_saved(db, tools.vault, tools.http)
        context["models"] = {name: client.list_models(name) for name in context["models"]}
    except ProviderError as error:
        # Everything except the choice of model still works.
        context["models_error"] = str(error)
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(
        request, "assistant_settings.html", context, status_code=status
    )
