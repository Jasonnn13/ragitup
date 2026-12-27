"""Connects assistants to Discord. Only this module talks to Discord."""

import asyncio
import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import discord

logger = logging.getLogger(__name__)

MAX_MESSAGE = 2000
# After an hour without a message, a person's next question starts a new conversation.
CONVERSATION_SECONDS = 3600
FIRST_RETRY = 5
LAST_RETRY = 300

# The generation of the data and the ID in it, because a restore gives IDs another meaning.
Conversation = tuple[int, int]
# Gets the assistant's ID, the conversation and the question. None means: do not reply.
AnswerFunction = Callable[[int, Conversation | None, str], tuple[str, Conversation | None] | None]


class Bot(discord.Client):
    def __init__(self, assistant_id: int, answer: AnswerFunction) -> None:
        # Discord includes the text of messages that mention the bot or are sent to it directly,
        # so the bot does not need permission to read everything.
        super().__init__(
            intents=discord.Intents(guilds=True, messages=True),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.state_text = "Connecting"
        self._assistant_id = assistant_id
        self._answer = answer
        self._conversations: dict[tuple[int, int], tuple[Conversation | None, float]] = {}

    async def on_ready(self) -> None:
        self.state_text = f"Connected as {self.user}"

    async def on_resumed(self) -> None:
        self.state_text = f"Connected as {self.user}"

    async def on_disconnect(self) -> None:
        self.state_text = "Connection lost. Trying again"

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or self.user is None:
            return
        if message.guild is not None and self.user not in message.mentions:
            return
        question = message.content
        for mention in (f"<@{self.user.id}>", f"<@!{self.user.id}>"):
            question = question.replace(mention, "")
        now = time.monotonic()
        recent = now - CONVERSATION_SECONDS
        self._conversations = {
            key: value for key, value in self._conversations.items() if value[1] > recent
        }
        key = (message.channel.id, message.author.id)
        conversation, _ = self._conversations.get(key, (None, now))
        async with message.channel.typing():
            reply = await asyncio.to_thread(
                self._answer, self._assistant_id, conversation, question.strip()
            )
        if reply is None:
            return
        text, conversation = reply
        self._conversations[key] = (conversation, now)
        for part in split_message(text):
            await message.reply(part)


class Bots:
    """Keeps the wanted bots connected. Runs in the web app's event loop."""

    def __init__(
        self,
        wanted: Callable[[], dict[int, str]],
        answer: AnswerFunction,
        create: Callable[[int, AnswerFunction], Any] = Bot,
    ) -> None:
        self._wanted = wanted
        self._answer = answer
        self._create = create
        self._tasks: dict[int, tuple[str, asyncio.Task[None]]] = {}
        self._bots: dict[int, Any] = {}
        self._problems: dict[int, str] = {}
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

    def status(self, assistant_id: int) -> str:
        if problem := self._problems.get(assistant_id):
            return problem
        bot = self._bots.get(assistant_id)
        return str(bot.state_text) if bot else "Not connected"

    def _change(self, wanted: dict[int, str]) -> None:
        change = self._match(wanted)
        asyncio.run_coroutine_threadsafe(change, self._loop).result(timeout=15)

    async def _match(self, wanted: dict[int, str]) -> None:
        async with self._lock:
            for assistant_id, (token, task) in list(self._tasks.items()):
                if wanted.get(assistant_id) != token:
                    task.cancel()
                    await asyncio.wait([task])
                    del self._tasks[assistant_id]
                    self._problems.pop(assistant_id, None)
            for assistant_id, token in wanted.items():
                if assistant_id not in self._tasks:
                    task = asyncio.create_task(self._keep_connected(assistant_id, token))
                    self._tasks[assistant_id] = (token, task)

    async def _keep_connected(self, assistant_id: int, token: str) -> None:
        delay = FIRST_RETRY
        while True:
            bot = self._bots[assistant_id] = self._create(assistant_id, self._answer)
            try:
                # Reconnects by itself, except when the first sign-in fails.
                await bot.start(token)
            except discord.LoginFailure:
                self._problems[assistant_id] = (
                    "Discord did not accept the token. Copy it again from the developer portal."
                )
                return
            except Exception:
                logger.exception("The Discord bot of assistant %s stopped", assistant_id)
            finally:
                del self._bots[assistant_id]
                await bot.close()
            self._problems[assistant_id] = "Discord cannot be reached. Trying again"
            await asyncio.sleep(delay)
            del self._problems[assistant_id]
            delay = min(delay * 2, LAST_RETRY)


def split_message(text: str) -> list[str]:
    """Split a text at line ends or spaces, because Discord limits the length of a message."""
    parts = []
    while len(text) > MAX_MESSAGE:
        end = max(text.rfind("\n", 0, MAX_MESSAGE), text.rfind(" ", 0, MAX_MESSAGE))
        end = end if end > 0 else MAX_MESSAGE
        parts.append(text[:end])
        text = text[end:].lstrip()
    return [*parts, text] if text else parts
