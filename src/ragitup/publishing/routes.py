import json
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response, StreamingResponse

from ragitup.accounts.routes import require_account
from ragitup.assistants import store as conversations
from ragitup.assistants.routes import Assistant, Question, Rating, read_question, save_rating
from ragitup.assistants.service import MAX_QUESTION
from ragitup.assistants.streaming import answer_lines
from ragitup.db import Connection, Row, generation
from ragitup.forms import FormError
from ragitup.knowledge.routes import ToolsDep
from ragitup.publishing import service, store
from ragitup.publishing.chat_apps import CHAT_APPS
from ragitup.publishing.service import LookForm
from ragitup.web import PACKAGE, Db, content_policy, templates

WIDGET = (PACKAGE / "static" / "widget.js").read_text(encoding="utf-8")

public = APIRouter()
private = APIRouter(prefix="/assistants/{assistant_id}", dependencies=[Depends(require_account)])


def get_published(db: Db, public_id: str) -> Row:
    publication = store.find_published(db, public_id)
    if publication is None:
        raise HTTPException(404)
    return publication


def get_preview(look: Annotated[LookForm, Query()]) -> Row:
    try:
        return service.checked_look(look)
    except FormError as error:
        raise HTTPException(400) from error


Published = Annotated[Row, Depends(get_published)]


def get_published_assistant(db: Db, publication: Published) -> Row:
    return _assistant(db, publication)


async def get_question(
    request: Request, assistant: Annotated[Row, Depends(get_published_assistant)]
) -> AsyncIterator[Question]:
    async with read_question(request, assistant) as question:
        yield question


Preview = Annotated[Row, Depends(get_preview)]


@public.get("/embed/{public_id}.js")
def widget_script(request: Request, db: Db, publication: Published) -> Response:
    assistant = _assistant(db, publication)
    return _widget(request, assistant, publication, f"/embed/{publication['public_id']}")


@public.get("/embed/{public_id}")
def embedded_chat(request: Request, db: Db, publication: Published) -> Response:
    framed_by = " ".join(["'self'", *publication["allowed_sites"].split()])
    url = f"/chat/{publication['public_id']}"
    assistant = _assistant(db, publication)
    return _public_chat(request, assistant, publication, url, framed_by=framed_by)


@public.get("/chat/{public_id}")
def full_page_chat(request: Request, db: Db, publication: Published) -> Response:
    url = f"/chat/{publication['public_id']}"
    return _public_chat(request, _assistant(db, publication), publication, url)


@public.post("/chat/{public_id}")
def answer(
    request: Request,
    db: Db,
    tools: ToolsDep,
    publication: Published,
    question: Annotated[Question, Depends(get_question)],
) -> Response:
    assistant_id = publication["assistant_id"]
    started = generation(db)
    opened = conversations.find_conversation(db, assistant_id, question.conversation)
    if question.conversation and (opened is None or opened["channel"] != "web"):
        raise HTTPException(404)
    conversation_id = opened["id"] if opened else None
    state = request.app.state
    lines = answer_lines(
        state.database,
        lambda own_db: service.ask(
            own_db,
            tools,
            started,
            state.request_limit,
            assistant_id,
            "web",
            conversation_id,
            question.text,
            question.user,
            question.uploads,
            question.web,
            question.thorough,
        ),
        public=True,
    )
    return StreamingResponse(lines, media_type="application/x-ndjson")


@public.post("/chat/{public_id}/rating")
def rate(
    db: Db,
    publication: Published,
    message: Annotated[int, Form()],
    rating: Rating,
    conversation: Annotated[str, Form()] = "",
) -> Response:
    return save_rating(db, publication["assistant_id"], "web", conversation, message, rating)


@private.get("/publish")
def show_publish(
    request: Request, db: Db, assistant: Assistant, saved: bool = False, place: str = ""
) -> Response:
    return _publish_page(request, db, assistant, saved=saved, place=place)


@private.post("/publish")
def save_look(
    request: Request, db: Db, assistant: Assistant, form: Annotated[LookForm, Form()]
) -> Response:
    try:
        service.save_look(db, assistant["id"], form)
    except FormError as error:
        return _publish_page(request, db, assistant, look=form, look_error=str(error), place="web")
    return _go(assistant, "web", saved=True)


@private.post("/publish/state")
def change_state(
    request: Request, db: Db, assistant: Assistant, action: Annotated[str, Form()] = ""
) -> Response:
    if action not in {"publish", "unpublish"}:
        raise HTTPException(400)
    store.set_published(db, assistant["id"], action == "publish")
    request.app.state.bots.refresh()
    return _go(assistant)


@private.post("/publish/bots/{channel}")
def change_bot(
    request: Request,
    db: Db,
    assistant: Assistant,
    channel: str,
    action: Annotated[str, Form()] = "",
    token: Annotated[str, Form()] = "",
    thorough: Annotated[bool, Form()] = False,
    web: Annotated[bool, Form()] = False,
    only_chosen: Annotated[bool, Form()] = False,
) -> Response:
    if channel not in CHAT_APPS:
        raise HTTPException(404)
    if action not in {"connect", "remove", "save"}:
        raise HTTPException(400)
    if action == "save":
        choices = {"thorough": thorough, "search_web": web}
        if channel == "telegram":
            choices["only_chosen"] = only_chosen
        store.save_choices(db, channel, assistant["id"], choices)
        return _go(assistant, channel, saved=True)
    try:
        if action == "remove":
            store.delete_bot(db, channel, assistant["id"])
        else:
            service.save_bot(db, request.app.state.vault, channel, assistant["id"], token)
    except FormError as error:
        return _publish_page(
            request, db, assistant, bot_errors={channel: str(error)}, place=channel
        )
    request.app.state.bots.refresh()
    return _go(assistant, channel)


@private.post("/publish/telegram/chats")
def change_chats(
    request: Request,
    db: Db,
    assistant: Assistant,
    chat: Annotated[int, Form()],
    action: Annotated[str, Form()] = "",
) -> Response:
    """Choose who may ask the Telegram bot, from those who tried, or remove someone."""
    if action not in {"add", "remove"}:
        raise HTTPException(400)
    if action == "remove":
        store.delete_chat(db, assistant["id"], chat)
        return _go(assistant, "telegram")
    bot = request.app.state.bots.running("telegram", assistant["id"])
    if bot is None or chat not in bot.refused:
        problem = "RagItUp was restarted and no longer knows who that is. Let them write again."
        return _publish_page(
            request, db, assistant, bot_errors={"telegram": problem}, place="telegram"
        )
    store.add_chat(db, assistant["id"], chat, bot.refused[chat])
    return _go(assistant, "telegram")


@private.get("/preview")
def preview_page(request: Request, assistant: Assistant, look: Preview) -> Response:
    """An empty page with the widget on it, as another website would show it."""
    context = {"assistant": assistant, "query": request.url.query}
    headers = {"Content-Security-Policy": content_policy("'self'")}
    return templates.TemplateResponse(request, "preview.html", context, headers=headers)


@private.get("/preview.js")
def preview_script(request: Request, assistant: Assistant, look: Preview) -> Response:
    url = f"/assistants/{assistant['id']}/preview-chat?{request.url.query}"
    return _widget(request, assistant, look, url)


@private.get("/preview-chat")
def preview_chat(request: Request, assistant: Assistant, look: Preview) -> Response:
    url = f"/assistants/{assistant['id']}/chat"
    return _public_chat(request, assistant, look, url, framed_by="'self'", preview=True)


def _assistant(db: Connection, publication: Row) -> Row:
    assistant = conversations.get_assistant(db, publication["assistant_id"])
    if assistant is None:
        raise HTTPException(404)
    return assistant


def _widget(request: Request, assistant: Row, look: Row, path: str) -> Response:
    config = {
        "url": str(request.base_url).rstrip("/") + path,
        "name": look["title"] or assistant["name"],
        "color": look["color"],
        "textColor": service.text_color(look["color"]),
        "position": look["position"],
    }
    script = WIDGET.replace("WIDGET_CONFIG", json.dumps(config), 1)
    return Response(script, media_type="text/javascript")


def _public_chat(
    request: Request,
    assistant: Row,
    look: Row,
    action: str,
    framed_by: str | None = None,
    preview: bool = False,
) -> Response:
    context = {
        "assistant": assistant,
        "look": look,
        "text_on": service.text_color,
        "action": action,
        "embedded": framed_by is not None,
        "preview": preview,
        "max_question": MAX_QUESTION,
    }
    headers = {"Content-Security-Policy": content_policy(framed_by or "'none'")}
    return templates.TemplateResponse(request, "public_chat.html", context, headers=headers)


def _publish_page(request: Request, db: Connection, assistant: Row, **context: Any) -> Response:
    publication = store.get_publication(db, assistant["id"])
    address = str(request.base_url)
    failed = "look_error" in context or "bot_errors" in context
    context.setdefault("look", publication)
    bots = request.app.state.bots
    saved_bots = {channel: store.get_bot(db, channel, assistant["id"]) for channel in CHAT_APPS}
    chats = store.list_chats(db, assistant["id"])
    telegram = bots.running("telegram", assistant["id"])
    known = {chat["chat_id"] for chat in chats}
    context |= {
        "assistant": assistant,
        "publication": publication,
        "themes": service.THEMES,
        "positions": service.POSITIONS,
        "link": f"{address}chat/{publication['public_id']}",
        "snippet": f'<script src="{address}embed/{publication["public_id"]}.js" defer></script>',
        "hard_to_read": publication["own_colors"]
        and service.contrast(publication["background"], publication["text_color"])
        < service.READABLE_CONTRAST,
        "only_here": request.url.hostname in {"localhost", "127.0.0.1"},
        "chat_apps": CHAT_APPS,
        # The settings and the status of each bot that the assistant has.
        "bots": {
            channel: bot | {"status": bots.status(channel, assistant["id"])}
            for channel, bot in saved_bots.items()
            if bot
        },
        "discord": bots.running("discord", assistant["id"]),
        "chats": chats,
        # Newest first.
        "refused": [
            (chat, name)
            for chat, name in reversed((dict(telegram.refused) if telegram else {}).items())
            if chat not in known
        ],
    }
    status = 400 if failed else 200
    return templates.TemplateResponse(request, "publish.html", context, status_code=status)


def _go(assistant: Row, place: str = "", saved: bool = False) -> Response:
    """Return to the page, with this place to publish opened."""
    url = f"/assistants/{assistant['id']}/publish"
    if place:
        url += f"?place={place}{'&saved=1' if saved else ''}#{place}"
    return RedirectResponse(url, status_code=303)
