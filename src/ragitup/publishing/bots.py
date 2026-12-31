"""Keeps the bots of assistants connected, whichever chat app they are in."""

import asyncio
import logging
import re
import time
from collections.abc import Callable, Coroutine, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from io import BytesIO
from typing import Any, BinaryIO

from ragitup.assistants.attachments import Upload
from ragitup.forms import FormError

logger = logging.getLogger(__name__)

# The longest message that every chat app accepts.
MAX_MESSAGE = 2000
# After an hour without a message, a person's next question starts a new conversation.
CONVERSATION_SECONDS = 3600
FIRST_RETRY = 5
LAST_RETRY = 300
DOWNLOAD_SECONDS = 30

# The chat app and the assistant's ID.
Key = tuple[str, int]
# The generation of the data and the ID in it, because a restore gives IDs another meaning.
Conversation = tuple[int, int]
Reply = tuple[str, Conversation | None]
# Gets the assistant's ID, the conversation, the question and its files. None: do not reply.
AnswerFunction = Callable[[int, Conversation | None, str, Sequence[Upload]], Reply | None]
# Gets the assistant's ID. Returns the IDs of the chats that get answers, or None for all.
ChosenFunction = Callable[[int], set[int] | None]


class TokenRejected(Exception):
    """The chat app did not accept the bot's token."""


@dataclass(frozen=True)
class ChatApp:
    name: str
    # Where people get the token.
    portal: str
    token: re.Pattern[str]
    create: Callable[[int, AnswerFunction, ChosenFunction], Any]


class Memory:
    """The conversation each person has with a bot."""

    def __init__(self) -> None:
        self._conversations: dict[tuple[int, int], tuple[Conversation | None, float]] = {}

    def recall(self, chat: int, person: int) -> Conversation | None:
        recent = time.monotonic() - CONVERSATION_SECONDS
        self._conversations = {
            key: value for key, value in self._conversations.items() if value[1] > recent
        }
        conversation, _ = self._conversations.get((chat, person), (None, 0))
        return conversation

    def keep(self, chat: int, person: int, conversation: Conversation | None) -> None:
        self._conversations[chat, person] = (conversation, time.monotonic())


class Bots:
    """Keeps the wanted bots connected. Runs in the web app's event loop."""

    def __init__(
        self,
        apps: Mapping[str, ChatApp],
        wanted: Callable[[], dict[Key, str]],
        answer: Callable[[str, int, Conversation | None, str, Sequence[Upload]], Reply | None],
        chosen: ChosenFunction,
    ) -> None:
        self._apps = apps
        self._wanted = wanted
        self._answer = answer
        self._chosen = chosen
        self._tasks: dict[Key, tuple[str, asyncio.Task[None]]] = {}
        self._bots: dict[Key, Any] = {}
        self._problems: dict[Key, str] = {}
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        await self._match(self._wanted())

    async def stop(self) -> None:
        await self._match({})

    def refresh(self) -> None:
        """Connect and disconnect bots after a change. Called from the threads of requests."""
        self._change(self._wanted())

    @contextmanager
    def disconnected(self) -> Iterator[None]:
        """Disconnect all bots during the block. After it they have forgotten all conversations."""
        self._change({})
        try:
            yield
        finally:
            self.refresh()

    def status(self, channel: str, assistant_id: int) -> str:
        key = channel, assistant_id
        if problem := self._problems.get(key):
            return problem
        bot = self._bots.get(key)
        return str(bot.state_text) if bot else "Not connected"

    def running(self, channel: str, assistant_id: int) -> Any | None:
        """Return the bot itself, for what only one chat app has."""
        return self._bots.get((channel, assistant_id))

    def _change(self, wanted: dict[Key, str]) -> None:
        change = self._match(wanted)
        asyncio.run_coroutine_threadsafe(change, self._loop).result(timeout=15)

    async def _match(self, wanted: dict[Key, str]) -> None:
        async with self._lock:
            for key, (token, task) in list(self._tasks.items()):
                if wanted.get(key) != token:
                    task.cancel()
                    await asyncio.wait([task])
                    del self._tasks[key]
                    self._problems.pop(key, None)
            for key, token in wanted.items():
                if key not in self._tasks:
                    self._tasks[key] = (
                        token,
                        asyncio.create_task(self._keep_connected(key, token)),
                    )

    async def _keep_connected(self, key: Key, token: str) -> None:
        channel, assistant_id = key
        app = self._apps[channel]
        delay = FIRST_RETRY
        while True:
            bot = self._bots[key] = app.create(
                assistant_id, partial(self._answer, channel), self._chosen
            )
            try:
                # Reconnects by itself, except when the first sign-in fails.
                await bot.start(token)
            except TokenRejected:
                self._problems[key] = (
                    f"{app.name} did not accept the token. Copy it again from {app.portal}"
                )
                return
            except Exception:
                logger.exception("The %s bot of assistant %s stopped", app.name, assistant_id)
            finally:
                del self._bots[key]
                await bot.close()
            self._problems[key] = f"{app.name} cannot be reached. Trying again"
            await asyncio.sleep(delay)
            del self._problems[key]
            delay = min(delay * 2, LAST_RETRY)


def sent_file(name: str, size: int, download: Callable[[], Coroutine[Any, Any, bytes]]) -> Upload:
    """Return a file from a chat app. It is downloaded only when its content is needed.

    Called in the event loop. The content is read in another thread, where questions are answered.
    """
    loop = asyncio.get_running_loop()

    def read() -> BinaryIO:
        waiting = asyncio.run_coroutine_threadsafe(download(), loop)
        try:
            return BytesIO(waiting.result(DOWNLOAD_SECONDS))
        except Exception as error:  # Each chat app raises its own.
            waiting.cancel()
            # Only its type, because the text can contain the address of the file.
            logger.warning("A file could not be downloaded: %s", type(error).__name__)
            raise FormError(f"{name}: the file could not be downloaded. Send it again.") from None

    return Upload(name, size, read)


def split_message(text: str) -> list[str]:
    """Split a text at line ends or spaces, because chat apps limit the length of a message."""
    parts = []
    while len(text) > MAX_MESSAGE:
        end = max(text.rfind("\n", 0, MAX_MESSAGE), text.rfind(" ", 0, MAX_MESSAGE))
        end = end if end > 0 else MAX_MESSAGE
        parts.append(text[:end])
        text = text[end:].lstrip()
    return [*parts, text] if text else parts
