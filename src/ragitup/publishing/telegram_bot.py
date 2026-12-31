"""Connects assistants to Telegram. Only this module talks to Telegram."""

import asyncio
import logging
import re
from contextlib import suppress
from functools import partial
from typing import Any

import httpx

from ragitup.assistants.attachments import MAX_FILE_BYTES, Upload
from ragitup.publishing import bots
from ragitup.publishing.bots import (
    AnswerFunction,
    ChosenFunction,
    Memory,
    TokenRejected,
    sent_file,
    split_message,
)

logger = logging.getLogger(__name__)
# It would log the address of every request, and Telegram wants the token in the address.
logging.getLogger("httpx").setLevel(logging.WARNING)

ADDRESS = "https://api.telegram.org"
# Seconds that Telegram waits for a new message before it answers a request for messages.
LONG_POLL = 50
# Telegram shows that the bot is typing for 5 seconds.
TYPING_SECONDS = 4
SEND_ATTEMPTS = 3
CONFLICT = 409
MAX_REFUSED = 20
MAX_NAME = 200
# Telegram sends each file of an album as a message of its own, shortly after one another.
ALBUM_SECONDS = 1
# What a message can contain, with a name for files that have none.
FILES = {
    "document": "file",
    "video": "video.mp4",
    "audio": "audio.mp3",
    "voice": "voice.ogg",
    "video_note": "video.mp4",
}


class TelegramError(Exception):
    """A request failed. The text is safe to log."""

    def __init__(self, reason: str, status: int = 0, wait: float | None = None) -> None:
        super().__init__(reason)
        self.status = status
        # Seconds after which Telegram accepts requests again.
        self.wait = wait


class Bot:
    def __init__(
        self,
        assistant_id: int,
        answer: AnswerFunction,
        chosen: ChosenFunction,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.state_text = "Connecting"
        self._assistant_id = assistant_id
        self._answer = answer
        self._chosen = chosen
        # The names of the latest chats that got no answer, by their ID. Their text is not kept.
        self.refused: dict[int, str] = {}
        self._memory = Memory()
        self._http = httpx.AsyncClient(
            transport=transport, timeout=httpx.Timeout(10, read=LONG_POLL + 15)
        )
        self._answering: set[asyncio.Task[None]] = set()
        # The messages of albums that are still arriving, by the album's ID.
        self._albums: dict[str, list[dict[str, Any]]] = {}

    async def start(self, token: str) -> None:
        """Answer messages until the bot is stopped."""
        self._address = f"{ADDRESS}/bot{token}"
        self._files_address = f"{ADDRESS}/file/bot{token}"
        me = await self._call("getMe")
        self._id = me["id"]
        # Also the command of a group, such as /ask@helper_bot.
        self._mention = re.compile(rf"(?<!\w)(/\w+)?@{re.escape(me['username'])}\b", re.IGNORECASE)
        # Asks only for the newest message, which confirms all that came while the bot was off.
        offset = -1
        delay = bots.FIRST_RETRY
        while True:
            try:
                updates = await self._call(
                    "getUpdates",
                    offset=offset,
                    timeout=0 if offset < 0 else LONG_POLL,
                    allowed_updates=["message"],
                )
            except TelegramError as error:
                self.state_text = (
                    "Another program uses this bot. Stop it, or create a bot only for RagItUp"
                    if error.status == CONFLICT
                    else "Connection lost. Trying again"
                )
                await asyncio.sleep(error.wait or delay)
                delay = min(delay * 2, bots.LAST_RETRY)
                continue
            self.state_text = f"Connected as @{me['username']}"
            delay = bots.FIRST_RETRY
            if offset >= 0:
                for update in updates:
                    if "message" in update:
                        self._start_answer(update["message"])
            offset = max([0, offset, *(update["update_id"] + 1 for update in updates)])

    async def close(self) -> None:
        for task in self._answering:
            task.cancel()
        await asyncio.gather(*self._answering, return_exceptions=True)
        await self._http.aclose()

    def _start_answer(self, message: dict[str, Any]) -> None:
        album = message.get("media_group_id")
        if album in self._albums:
            self._albums[album].append(message)
            return
        messages = [message]
        if album is not None:
            self._albums[album] = messages
        # Not awaited, so one slow answer does not hold up the next question.
        task = asyncio.create_task(self._reply(messages, album))
        self._answering.add(task)
        task.add_done_callback(self._answering.discard)

    async def _reply(self, messages: list[dict[str, Any]], album: str | None) -> None:
        if album is not None:
            await asyncio.sleep(ALBUM_SECONDS)
            del self._albums[album]
        try:
            await self._try_reply(messages)
        except TelegramError as error:
            logger.warning("A reply could not be sent to Telegram: %s", error)
        except Exception:
            logger.exception("A message from Telegram could not be answered")

    async def _try_reply(self, messages: list[dict[str, Any]]) -> None:
        # Only one message of an album has the text.
        message = next((item for item in messages if item.get("caption")), messages[0])
        sender = message.get("from")
        question = self._question(message)
        if sender is None or sender["is_bot"] or question is None:
            return
        chat = message["chat"]["id"]
        # The ID of a direct chat is the one of the person. In a group everyone reads the answer,
        # so there the group must be chosen.
        chosen = await asyncio.to_thread(self._chosen, self._assistant_id)
        if chosen is not None and chat not in chosen:
            self._refuse(message["chat"])
            return
        files = [file for item in messages for file in self._files(item)]
        target = {"chat_id": chat}
        if message.get("is_topic_message"):
            target["message_thread_id"] = message["message_thread_id"]
        conversation = self._memory.recall(chat, sender["id"])
        typing = asyncio.create_task(self._show_typing(target))
        try:
            reply = await asyncio.to_thread(
                self._answer, self._assistant_id, conversation, question, files
            )
        finally:
            typing.cancel()
        if reply is None:
            return
        text, conversation = reply
        self._memory.keep(chat, sender["id"], conversation)
        for part in split_message(text):
            await self._send(target, message["message_id"], part)

    def _refuse(self, chat: dict[str, Any]) -> None:
        """Remember who asked, so that the builder can choose them."""
        names = [chat.get("title"), chat.get("first_name"), chat.get("last_name")]
        names.append(f"(@{chat['username']})" if chat.get("username") else None)
        # Broken characters, which the database does not accept, become question marks.
        name = " ".join(filter(None, names)).encode(errors="replace").decode().replace("\0", "")
        self.refused.pop(chat["id"], None)
        self.refused[chat["id"]] = name[:MAX_NAME] or "Without a name"
        if len(self.refused) > MAX_REFUSED:
            del self.refused[next(iter(self.refused))]

    def _question(self, message: dict[str, Any]) -> str | None:
        """Return the text without mention and command, or None if it was not meant for the bot."""
        text = message.get("text") or message.get("caption", "")
        private = message["chat"]["type"] == "private"
        replied_to = message.get("reply_to_message", {}).get("from", {}).get("id")
        if not private and replied_to != self._id and not self._mention.search(text):
            return None
        text = self._mention.sub("", text).strip()
        # Telegram sends /start when someone opens the bot.
        return re.sub(r"^/\w+(?=\s|$)", "", text).strip()

    def _files(self, message: dict[str, Any]) -> list[Upload]:
        found = [(name, message[kind]) for kind, name in FILES.items() if kind in message]
        if "photo" in message:
            # The same picture in several sizes, the largest last.
            found.append(("photo.jpg", message["photo"][-1]))
        return [
            sent_file(
                file.get("file_name") or name,
                file.get("file_size", 0),
                partial(self._download, file["file_id"]),
            )
            for name, file in found
        ]

    async def _download(self, file_id: str) -> bytes:
        file = await self._call("getFile", file_id=file_id)
        content = b""
        try:
            address = f"{self._files_address}/{file['file_path']}"
            async with self._http.stream("GET", address) as response:
                response.raise_for_status()
                async for block in response.aiter_bytes(1024**2):
                    content += block
                    if len(content) > MAX_FILE_BYTES:  # The stated size was wrong.
                        break
        except httpx.HTTPError as error:
            # Without the cause, which contains the address with the token.
            raise TelegramError(f"A download failed with {type(error).__name__}") from None
        return content

    async def _show_typing(self, target: dict[str, int]) -> None:
        with suppress(TelegramError, TokenRejected):
            while True:
                await self._call("sendChatAction", **target, action="typing")
                await asyncio.sleep(TYPING_SECONDS)

    async def _send(self, target: dict[str, int], reply_to: int, text: str) -> None:
        for attempt in range(1, SEND_ATTEMPTS + 1):
            try:
                await self._call(
                    "sendMessage",
                    **target,
                    text=text,
                    reply_parameters={"message_id": reply_to, "allow_sending_without_reply": True},
                    # Otherwise Telegram opens the first link in the text.
                    link_preview_options={"is_disabled": True},
                )
                return
            except TelegramError as error:
                if error.wait is None or attempt == SEND_ATTEMPTS:
                    raise
                await asyncio.sleep(error.wait)

    async def _call(self, method: str, **values: Any) -> Any:
        try:
            response = await self._http.post(f"{self._address}/{method}", json=values)
            body = response.json()
        except (httpx.HTTPError, ValueError) as error:
            # Without the cause, which could contain the address with the token.
            raise TelegramError(f"{method} failed with {type(error).__name__}") from None
        if response.status_code in {401, 404}:
            raise TokenRejected
        if not body.get("ok"):
            wait = body.get("parameters", {}).get("retry_after")
            reason = f"{method} failed: {body.get('description')}"
            raise TelegramError(reason, response.status_code, wait)
        return body["result"]
