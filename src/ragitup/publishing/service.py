import logging
import re
import threading
import time
from collections import deque
from collections.abc import Iterator, Sequence

import psycopg
from pydantic import BaseModel

from ragitup.assistants import service as assistants
from ragitup.assistants import store as conversations
from ragitup.assistants.attachments import Upload
from ragitup.assistants.service import NO_FILES
from ragitup.assistants.streaming import NOT_AVAILABLE
from ragitup.assistants.thorough import Searching
from ragitup.crypto import DecryptError, Vault
from ragitup.db import Connection, Database, Row, generation
from ragitup.forms import FormError, whole_number
from ragitup.knowledge.service import Tools
from ragitup.providers.client import ProviderError
from ragitup.publishing import store
from ragitup.publishing.bots import Conversation, Key, Reply
from ragitup.publishing.chat_apps import CHAT_APPS
from ragitup.retrieval.index import IndexUnavailable
from ragitup.websearch.tavily import WebSearchError

logger = logging.getLogger(__name__)

THEMES = {"auto": "Same as the visitor's device", "light": "Light", "dark": "Dark"}
POSITIONS = {"right": "Bottom right", "left": "Bottom left"}
MAX_VISITOR = 255
NO_WEB = "The web could not be searched. Try again later."
NO_QUESTION = "Write your question in the same message as the files."
FILES_IN_PART = "Only the passages of the long files that fit the question were used."
# What the WCAG guidelines ask for normal text.
READABLE_CONTRAST = 4.5
_LINK = re.compile(r"https?://[^\s/][^\s]*")
_SITE = re.compile(r"https?://(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)*(:\d{1,5})?")


class LookForm(BaseModel):
    """The fields as text. An unchecked box is empty, like everything a browser leaves out."""

    title: str = ""
    color: str = ""
    theme: str = ""
    position: str = ""
    subtitle: str = ""
    footer: str = ""
    footer_link: str = ""
    hide_picture: str = ""
    whole_answers: str = ""
    own_colors: str = ""
    background: str = "#faf9f5"
    text_color: str = "#1f1e1b"
    header_color: str = "#ebe6da"
    footer_color: str = "#ebe6da"
    allowed_sites: str = ""
    hourly_limit: str = ""


class Unpublished(Exception):
    """The assistant may not answer outside the dashboard."""


class RequestLimit:
    """Counts questions per assistant during the last hour."""

    def __init__(self) -> None:
        self._asked: dict[int, deque[float]] = {}
        self._lock = threading.Lock()

    def take(self, assistant_id: int, limit: int, count: int = 1) -> bool:
        """Count a question as this many, or return False if that goes over the limit."""
        now = time.monotonic()
        with self._lock:
            asked = self._asked.setdefault(assistant_id, deque())
            while asked and asked[0] <= now - 3600:
                asked.popleft()
            # With a very low limit, an answer that counts more is still possible once an hour.
            if asked and len(asked) + count > limit:
                return False
            asked.extend([now] * count)
            return True


def save_look(db: Connection, assistant_id: int, form: LookForm) -> None:
    look = checked_look(form)
    sites = [line.strip().lower().rstrip("/") for line in form.allowed_sites.splitlines()]
    sites = [site for site in dict.fromkeys(sites) if site]
    for site in sites:
        if not _SITE.fullmatch(site):
            raise FormError(f"“{site}” must look like this: https://intranet.example.com")
    if len(sites) > 50:
        raise FormError("Enter at most 50 websites.")
    limit = whole_number("Questions per hour", form.hourly_limit, 1, 10_000)
    store.save_look(
        db, assistant_id, look | {"allowed_sites": "\n".join(sites), "hourly_limit": limit}
    )


def checked_look(form: LookForm) -> Row:
    look: Row = {
        "theme": form.theme,
        "position": form.position,
        "hide_picture": bool(form.hide_picture),
        "whole_answers": bool(form.whole_answers),
        "own_colors": bool(form.own_colors),
    }
    for name in ("color", "background", "text_color", "header_color", "footer_color"):
        look[name] = getattr(form, name)
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", look[name]):
            raise FormError("Choose a color.")
    if form.theme not in THEMES or form.position not in POSITIONS:
        raise FormError("Choose a theme and a position from the list.")
    for name, label, limit in (
        ("title", "Title", 100),
        ("subtitle", "Subtitle", 200),
        ("footer", "Footer", 200),
        ("footer_link", "Link of the footer", 500),
    ):
        look[name] = getattr(form, name).strip()
        if len(look[name]) > limit:
            raise FormError(f"{label} can have at most {limit} characters.")
    if look["footer_link"] and not _LINK.fullmatch(look["footer_link"]):
        raise FormError("The link of the footer must look like this: https://example.com/help")
    return look


def text_color(background: str) -> str:
    """Return black or white, whichever is easier to read on this color."""
    return max("#000000", "#ffffff", key=lambda text: contrast(text, background))


def contrast(one: str, other: str) -> float:
    """Return how different two colors are, from 1 to 21, as WCAG measures it."""
    dark, light = sorted((_luminance(one), _luminance(other)))
    return (light + 0.05) / (dark + 0.05)


def _luminance(color: str) -> float:
    channels = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    red, green, blue = (
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in channels
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def ask(
    db: Connection,
    tools: Tools,
    started: int,
    limit: RequestLimit,
    assistant_id: int,
    channel: str,
    conversation_id: int | None,
    question: str,
    visitor: str = "",
    uploads: Sequence[Upload] = (),
    search_web: bool = False,
    thorough: bool = False,
) -> Iterator[str | Searching | Row]:
    """Answer a question from outside the dashboard, if the assistant is published."""
    publication, assistant = _published(db, assistant_id)
    # At most that many searches, each with requests to the models.
    count = assistant["max_searches"] if thorough else 1
    if not limit.take(assistant_id, publication["hourly_limit"], count):
        raise FormError("Too many questions were asked. Try again later.")
    yield from assistants.ask(
        db,
        tools,
        started,
        assistant,
        channel,
        conversation_id,
        question,
        visitor=visitor.strip()[:MAX_VISITOR],
        uploads=uploads,
        search_web=search_web,
        thorough=thorough,
    )


def _published(db: Connection, assistant_id: int) -> tuple[Row, Row]:
    publication = store.get_publication(db, assistant_id)
    assistant = conversations.get_assistant(db, assistant_id)
    if assistant is None or not publication["published"]:
        raise Unpublished
    return publication, assistant


def answer_in_chat_app(
    database: Database,
    tools: Tools,
    limit: RequestLimit,
    channel: str,
    assistant_id: int,
    conversation: Conversation | None,
    question: str,
    uploads: Sequence[Upload] = (),
) -> Reply | None:
    """Return the reply and its conversation, or None if the bot must stay silent."""
    try:
        with database.connection() as db:
            _, assistant = _published(db, assistant_id)
            bot = store.get_bot(db, channel, assistant_id)
            if bot is None:  # It was removed just now.
                return None
            if not question and uploads:
                return NO_QUESTION if assistant["allow_files"] else NO_FILES, conversation
            if not question:
                return assistant["greeting"] or "Ask me a question.", conversation
            started = generation(db)
            if conversation and conversation[0] != started:
                conversation = None
            conversation_id = conversation[1] if conversation else None
            for item in ask(
                db,
                tools,
                started,
                limit,
                assistant_id,
                channel,
                conversation_id,
                question,
                uploads=uploads,
                search_web=bot["search_web"] and assistant["searches_web"],
                thorough=bot["thorough"] and assistant["allow_thorough"],
            ):
                if isinstance(item, dict):
                    return _with_sources(db, item), (started, item["conversation_id"])
    except (Unpublished, psycopg.IntegrityError):  # Also when it was deleted just now.
        return None
    except FormError as error:
        return str(error), conversation
    except (ProviderError, IndexUnavailable) as error:
        logger.warning("A question from %s could not be answered: %s", channel, error.args[0])
    except WebSearchError as error:
        logger.warning("The web could not be searched: %s", error)
        return NO_WEB, conversation
    except psycopg.OperationalError:
        logger.exception("The database could not be used")
    return NOT_AVAILABLE, conversation


def _with_sources(db: Connection, message: Row) -> str:
    sources = conversations.list_citations(db, message["id"])
    # Discord shows no preview of a link in angle brackets.
    links = {source["number"]: f" <{source['url']}>" if source["url"] else "" for source in sources}
    names = ", ".join(
        f"[{source['number']}] {source['document_name']}{links[source['number']]}"
        for source in sources
    )
    text = str(message["answer"])
    if names:
        text += f"\n\nSources: {names}"
    if message["files_in_part"]:
        text += f"\n\n{FILES_IN_PART}"
    return text


def save_bot(db: Connection, vault: Vault, channel: str, assistant_id: int, token: str) -> None:
    token = token.strip()
    app = CHAT_APPS[channel]
    if not app.token.fullmatch(token):
        raise FormError(f"Enter the bot token exactly as {app.name} shows it, without spaces.")
    others = {
        bot["assistant_id"]: _token(vault, channel, bot) for bot in store.list_bots(db, channel)
    }
    if any(used == token for other, used in others.items() if other != assistant_id):
        raise FormError(
            f"Another assistant already uses this bot. Create a second bot in {app.name}."
        )
    store.save_bot(db, channel, assistant_id, vault.encrypt(token))


def chosen_chats(database: Database, assistant_id: int) -> set[int] | None:
    """Return the chats that get answers from the assistant's Telegram bot, or None if all do."""
    with database.connection() as db:
        bot = store.get_bot(db, "telegram", assistant_id)
        if bot is not None and not bot["only_chosen"]:
            return None
        return {chat["chat_id"] for chat in store.list_chats(db, assistant_id)}


def wanted_bots(database: Database, vault: Vault) -> dict[Key, str]:
    """Return the token of each bot that should be connected."""
    with database.connection() as db:
        bots = {
            (channel, bot["assistant_id"]): _token(vault, channel, bot)
            for channel in CHAT_APPS
            for bot in store.list_bots(db, channel)
            if bot["published"]
        }
    return {key: token for key, token in bots.items() if token}


def _token(vault: Vault, channel: str, bot: Row) -> str | None:
    try:
        return vault.decrypt(bot["token_encrypted"])
    except DecryptError:
        logger.warning("The %s token of assistant %s cannot be read", channel, bot["assistant_id"])
        return None
