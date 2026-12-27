import logging
import re
import threading
import time
from collections import deque
from collections.abc import Iterator

import psycopg
from pydantic import BaseModel

from ragitup.assistants import service as assistants
from ragitup.assistants import store as conversations
from ragitup.assistants.streaming import NOT_AVAILABLE
from ragitup.crypto import DecryptError, Vault
from ragitup.db import Connection, Database, Row, generation
from ragitup.forms import FormError, whole_number
from ragitup.knowledge.service import Tools
from ragitup.providers.client import ProviderError
from ragitup.publishing import store
from ragitup.retrieval.index import IndexUnavailable

logger = logging.getLogger(__name__)

THEMES = {"auto": "Same as the visitor's device", "light": "Light", "dark": "Dark"}
POSITIONS = {"right": "Bottom right", "left": "Bottom left"}
_SITE = re.compile(r"https?://(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)*(:\d{1,5})?")


class LookForm(BaseModel):
    color: str = ""
    theme: str = ""
    position: str = ""
    subtitle: str = ""
    footer: str = ""
    allowed_sites: str = ""
    hourly_limit: str = ""


class Unpublished(Exception):
    """The assistant may not answer outside the dashboard."""


class RequestLimit:
    """Counts questions per assistant during the last hour."""

    def __init__(self) -> None:
        self._asked: dict[int, deque[float]] = {}
        self._lock = threading.Lock()

    def take(self, assistant_id: int, limit: int) -> bool:
        """Count a question, or return False if the limit is reached."""
        now = time.monotonic()
        with self._lock:
            asked = self._asked.setdefault(assistant_id, deque())
            while asked and asked[0] <= now - 3600:
                asked.popleft()
            if len(asked) >= limit:
                return False
            asked.append(now)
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


def checked_look(form: LookForm) -> dict[str, str]:
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", form.color):
        raise FormError("Choose a color.")
    if form.theme not in THEMES or form.position not in POSITIONS:
        raise FormError("Choose a theme and a position from the list.")
    look = {"color": form.color, "theme": form.theme, "position": form.position}
    for name, label in (("subtitle", "Subtitle"), ("footer", "Footer")):
        look[name] = str(getattr(form, name)).strip()
        if len(look[name]) > 200:
            raise FormError(f"{label} can have at most 200 characters.")
    return look


def text_color(background: str) -> str:
    """Return black or white, whichever is easier to read on this color (WCAG contrast)."""
    channels = [int(background[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    red, green, blue = (
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in channels
    )
    luminance = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return "#000000" if luminance > 0.179 else "#ffffff"


def ask(
    db: Connection,
    tools: Tools,
    started: int,
    limit: RequestLimit,
    assistant_id: int,
    channel: str,
    conversation_id: int | None,
    question: str,
) -> Iterator[str | Row]:
    """Answer a question from outside the dashboard, if the assistant is published."""
    publication = store.get_publication(db, assistant_id)
    assistant = conversations.get_assistant(db, assistant_id)
    if assistant is None or not publication["published"]:
        raise Unpublished
    if not limit.take(assistant_id, publication["hourly_limit"]):
        raise FormError("Too many questions were asked. Try again later.")
    yield from assistants.ask(db, tools, started, assistant, channel, conversation_id, question)


def answer_in_discord(
    database: Database,
    tools: Tools,
    limit: RequestLimit,
    assistant_id: int,
    conversation: tuple[int, int] | None,
    question: str,
) -> tuple[str, tuple[int, int] | None] | None:
    """Return the reply and its conversation, or None if the bot must stay silent."""
    try:
        with database.connection() as db:
            started = generation(db)
            if conversation and conversation[0] != started:
                conversation = None
            conversation_id = conversation[1] if conversation else None
            for item in ask(
                db, tools, started, limit, assistant_id, "discord", conversation_id, question
            ):
                if not isinstance(item, str):
                    return _with_sources(db, item), (started, item["conversation_id"])
    except (Unpublished, psycopg.IntegrityError):  # Also when it was deleted just now.
        return None
    except FormError as error:
        return str(error), conversation
    except (ProviderError, IndexUnavailable) as error:
        logger.warning("A question from Discord could not be answered: %s", error.args[0])
    except psycopg.OperationalError:
        logger.exception("The database could not be used")
    return NOT_AVAILABLE, conversation


def _with_sources(db: Connection, message: Row) -> str:
    sources = conversations.list_citations(db, message["id"])
    names = ", ".join(f"[{source['number']}] {source['document_name']}" for source in sources)
    return f"{message['answer']}\n\nSources: {names}" if names else str(message["answer"])


def save_bot(db: Connection, vault: Vault, assistant_id: int, token: str) -> None:
    token = token.strip()
    if not re.fullmatch(r"[!-~]{20,200}", token):
        raise FormError("Enter the bot token exactly as Discord shows it, without spaces.")
    others = {bot["assistant_id"]: _token(vault, bot) for bot in store.list_bots(db)}
    if any(used == token for other, used in others.items() if other != assistant_id):
        raise FormError("Another assistant already uses this bot. Create a second bot in Discord.")
    store.save_bot(db, assistant_id, vault.encrypt(token))


def wanted_bots(database: Database, vault: Vault) -> dict[int, str]:
    """Return the token of each bot that should be connected, by assistant."""
    with database.connection() as db:
        bots = {
            bot["assistant_id"]: _token(vault, bot)
            for bot in store.list_bots(db)
            if bot["published"]
        }
    return {assistant_id: token for assistant_id, token in bots.items() if token}


def _token(vault: Vault, bot: Row) -> str | None:
    try:
        return vault.decrypt(bot["token_encrypted"])
    except DecryptError:
        logger.warning("The Discord token of assistant %s cannot be read", bot["assistant_id"])
        return None
