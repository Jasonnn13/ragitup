import asyncio
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import discord
import httpx
import httpx2
import pytest
from fastapi.testclient import TestClient

from ragitup.assistants.attachments import Upload
from ragitup.config import Config
from ragitup.main import create_app
from ragitup.publishing import bots
from ragitup.publishing.bots import (
    AnswerFunction,
    Bots,
    ChosenFunction,
    Conversation,
    TokenRejected,
    split_message,
)
from ragitup.publishing.chat_apps import CHAT_APPS
from ragitup.publishing.discord_bot import Bot
from ragitup.retrieval.index import Index
from tests.conftest import ADMIN, CONNECTION, DEFAULTS, FORM, LEAVE, Outside, stored_data, upload
from tests.test_assistants import change

TOKEN = "discord-token-for-tests"
OTHER_TOKEN = "another-token-for-tests"
QUESTION = "How many vacation days?"


class FakeBot:
    """Stands in for the connection to Discord."""

    running: list["FakeBot"] = []
    failures: list[Exception] = []

    def __init__(self, assistant_id: int, answer: AnswerFunction, chosen: ChosenFunction) -> None:
        self.assistant_id = assistant_id
        self.answer = answer
        self.state_text = "Connecting"
        self.token = ""

    async def start(self, token: str) -> None:
        if FakeBot.failures:
            raise FakeBot.failures.pop(0)
        self.token = token
        self.state_text = "Connected as helper"
        FakeBot.running.append(self)
        await asyncio.Event().wait()

    async def close(self) -> None:
        if self in FakeBot.running:
            FakeBot.running.remove(self)


APPS = {"discord": replace(CHAT_APPS["discord"], create=FakeBot)}


def eventually(check: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 15
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.01)


@pytest.fixture(autouse=True)
def no_leftovers() -> Iterator[None]:
    FakeBot.running, FakeBot.failures = [], []
    yield
    assert FakeBot.running == []


@pytest.fixture
def client(config: Config, outside: Outside, index: Index) -> Iterator[TestClient]:
    """A published assistant with the ID 1, whose bot connects to the stand-in."""
    app = create_app(config, httpx.MockTransport(outside), index, APPS)
    with TestClient(app, follow_redirects=False) as client:
        client.post("/setup", data=ADMIN)
        client.post("/models/new/openrouter", data=CONNECTION)
        client.post("/models/defaults", data=DEFAULTS)
        client.post("/knowledge", data={"name": "Handbook"})
        upload(client, "leave.txt", LEAVE)
        assert client.post("/assistants/new", data=FORM | {"multi_turn": ""}).status_code == 303
        set_state(client, "publish")
        yield client


def set_state(client: TestClient, action: str) -> None:
    client.post("/assistants/1/publish/state", data={"action": action})


def save_token(client: TestClient, token: str = TOKEN, assistant: int = 1) -> httpx2.Response:
    form = {"action": "connect", "token": token}
    response = client.post(f"/assistants/{assistant}/publish/bots/discord", data=form)
    return response


def tokens() -> list[str]:
    return [bot.token for bot in FakeBot.running]


def test_bot_connects_and_answers_with_sources(client: TestClient) -> None:
    assert save_token(client).status_code == 303
    eventually(lambda: tokens() == [TOKEN])
    page = client.get("/assistants/1/publish").text
    assert "Connected as helper" in page
    assert TOKEN not in page
    [bot] = FakeBot.running
    reply = bot.answer(1, None, QUESTION, ())
    assert reply is not None
    text, conversation = reply
    assert text == "Yes [1].\n\nSources: [1] leave.txt"
    assert bot.answer(1, conversation, QUESTION, ()) == (text, conversation)
    assert "Discord" in client.get("/assistants/1/questions").text


def test_deleted_conversation_does_not_silence_the_bot(client: TestClient) -> None:
    save_token(client)
    eventually(lambda: tokens() == [TOKEN])
    [bot] = FakeBot.running
    first = bot.answer(1, None, QUESTION, ())
    assert first is not None
    client.post("/assistants/1/questions/delete")
    second = bot.answer(1, first[1], QUESTION, ())
    assert second is not None
    assert second[0] == first[0]
    assert second[1] != first[1]


def test_unpublishing_disconnects_the_bot_and_silences_it(client: TestClient) -> None:
    save_token(client)
    eventually(lambda: tokens() == [TOKEN])
    [bot] = FakeBot.running
    set_state(client, "unpublish")
    assert tokens() == []
    assert bot.answer(1, None, QUESTION, ()) is None
    set_state(client, "publish")
    eventually(lambda: tokens() == [TOKEN])


def test_new_token_replaces_the_old_connection(client: TestClient) -> None:
    save_token(client)
    save_token(client, OTHER_TOKEN)
    eventually(lambda: tokens() == [OTHER_TOKEN])
    client.post("/assistants/1/publish/bots/discord", data={"action": "remove"})
    assert tokens() == []
    assert "Bot token" in client.get("/assistants/1/publish").text


def test_deleting_the_assistant_disconnects_its_bot(client: TestClient) -> None:
    save_token(client)
    eventually(lambda: tokens() == [TOKEN])
    client.post("/assistants/1/delete")
    assert tokens() == []


def test_one_bot_cannot_serve_two_assistants(client: TestClient) -> None:
    save_token(client)
    client.post("/assistants/new", data=FORM | {"name": "Other"})
    response = save_token(client, assistant=2)
    assert response.status_code == 400
    assert "already uses this bot" in response.text


@pytest.mark.parametrize("token", ["", "short", "with a space in the middle of it"])
def test_malformed_token_is_explained(client: TestClient, token: str) -> None:
    response = save_token(client, token)
    assert response.status_code == 400
    assert "Enter the bot token exactly" in response.text


def test_rejected_token_is_explained(client: TestClient) -> None:
    FakeBot.failures = [TokenRejected()]
    save_token(client)
    eventually(lambda: "did not accept the token" in client.get("/assistants/1/publish").text)


def test_failed_connection_is_tried_again(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bots, "FIRST_RETRY", 0.3)
    FakeBot.failures = [OSError("no network")]
    save_token(client)
    eventually(lambda: "cannot be reached" in client.get("/assistants/1/publish").text)
    eventually(lambda: tokens() == [TOKEN])
    assert "Connected as helper" in client.get("/assistants/1/publish").text


def test_bot_connects_again_after_a_restart_and_token_is_encrypted(
    client: TestClient, config: Config, outside: Outside, index: Index
) -> None:
    save_token(client)
    eventually(lambda: tokens() == [TOKEN])
    assert TOKEN.encode() not in stored_data(config)
    FakeBot.running.clear()
    app = create_app(config, httpx.MockTransport(outside), index, APPS)
    with TestClient(app):
        eventually(lambda: tokens() == [TOKEN])


def test_provider_problem_is_not_shown_in_discord(client: TestClient, outside: Outside) -> None:
    save_token(client)
    eventually(lambda: tokens() == [TOKEN])
    outside.reply = lambda request: httpx.Response(402)
    reply = FakeBot.running[0].answer(1, None, QUESTION, ())
    assert reply == ("The assistant is not available right now. Try again later.", None)


ME = SimpleNamespace(id=7, bot=True)
ADA = SimpleNamespace(id=1, bot=False)


class SentFile:
    """Stands in for a file of a message. It remembers whether it was downloaded."""

    def __init__(self, filename: str, content: bytes, size: int | None = None) -> None:
        self.filename = filename
        self.size = len(content) if size is None else size
        self.content = content
        self.downloads = 0

    async def read(self) -> bytes:
        self.downloads += 1
        if not self.content:
            raise discord.DiscordException("https://cdn.example/secret")
        return self.content


class Message:
    def __init__(
        self, content: str, author: Any = ADA, server: bool = True, files: tuple[SentFile, ...] = ()
    ) -> None:
        self.attachments = files
        self.content = content
        self.author = author
        self.guild = SimpleNamespace(id=5) if server else None
        self.mentions = [ME] if "<@7>" in content else []
        self.channel = SimpleNamespace(id=9, typing=self.typing)
        self.replies: list[str] = []

    @asynccontextmanager
    async def typing(self) -> Any:
        yield

    async def reply(self, text: str) -> None:
        self.replies.append(text)


@pytest.fixture
def heard(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[tuple[Conversation | None, str]]]:
    """Send messages to a real Bot, and return what reached the assistant."""
    monkeypatch.setattr(Bot, "user", ME)

    def send(*messages: Message) -> list[tuple[Conversation | None, str]]:
        questions: list[tuple[Conversation | None, str]] = []
        threads = set()

        def answer(
            assistant_id: int,
            conversation: Conversation | None,
            question: str,
            uploads: Sequence[Upload],
        ) -> tuple[str, Conversation]:
            questions.append((conversation, question))
            threads.add(threading.get_ident())
            return "x" * 2500, (5, 42)

        async def run() -> None:
            bot = Bot(1, answer)
            for message in messages:
                await bot.on_message(message)  # type: ignore[arg-type]

        asyncio.run(run())
        assert threading.get_ident() not in threads  # Answering must not block the app.
        return questions

    return send


def test_bot_answers_mentions_and_direct_messages(heard: Callable[..., Any]) -> None:
    mention, direct = Message("<@7> Leave?"), Message("And managers?", server=False)
    assert heard(mention, direct) == [(None, "Leave?"), ((5, 42), "And managers?")]
    assert [len(part) for part in mention.replies] == [2000, 500]


def test_bot_ignores_other_messages_and_other_bots(heard: Callable[..., Any]) -> None:
    other_bot = SimpleNamespace(id=2, bot=True)
    assert heard(Message("Hello all"), Message("<@7> Loop?", author=other_bot)) == []


def ask_with(client: TestClient, monkeypatch: pytest.MonkeyPatch, message: Message) -> str:
    """Send a message to a real Bot of the assistant with the ID 1, and return the reply."""
    save_token(client)
    eventually(lambda: tokens() == [TOKEN])
    monkeypatch.setattr(Bot, "user", ME)

    async def run() -> None:
        await Bot(1, FakeBot.running[0].answer).on_message(message)  # type: ignore[arg-type]

    asyncio.run(run())
    return "".join(message.replies)


def test_bot_uses_attached_files_only_if_the_builder_allows_it(
    client: TestClient, outside: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = SentFile("invoice.txt", b"The total is 1,250 euros.")
    refused = ask_with(client, monkeypatch, Message("<@7> Total?", files=(file,)))
    assert refused == "This assistant does not accept files."
    silent = Message("", server=False, files=(file,))
    assert ask_with(client, monkeypatch, silent) == "This assistant does not accept files."
    assert file.downloads == 0

    change(client, allow_files="on")
    message = Message("<@7> Total?", files=(file,))
    assert "Yes" in ask_with(client, monkeypatch, message)
    assert "The total is 1,250 euros." in outside.requests[-1].content.decode()
    silent = Message("", server=False, files=(file,))
    assert "Write your question" in ask_with(client, monkeypatch, silent)
    assert file.downloads == 1

    long = SentFile("manual.txt", b"Check the machine each week. " * 2_000)
    message = Message("<@7> Total?", files=(long,))
    assert "Only the passages of the long files" in ask_with(client, monkeypatch, message)


@pytest.mark.parametrize(
    ("file", "reason", "downloads"),
    [
        (SentFile("a.txt", b"A", 11 * 1024**2), "a.txt: the file is larger than 10 MB.", 0),
        (SentFile("a.txt", b"A" * 11 * 1024**2, 1), "a.txt: the file is larger than 10 MB.", 1),
        (SentFile("a.mp3", b"A"), "a.mp3: this type of file cannot be read.", 0),
        (SentFile("a.txt", b""), "a.txt: the file could not be downloaded.", 1),
    ],
)
def test_unsuitable_file_gets_a_reply_with_the_reason(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    file: SentFile,
    reason: str,
    downloads: int,
) -> None:
    change(client, allow_files="on")
    message = Message("<@7> Total?", files=(file,))
    assert reason in ask_with(client, monkeypatch, message)
    assert file.downloads == downloads
    assert "secret" not in caplog.text


def test_people_do_not_share_a_conversation(heard: Callable[..., Any]) -> None:
    eve = SimpleNamespace(id=2, bot=False)
    messages = Message("<@7> One"), Message("<@7> Two", author=eve)
    assert heard(*messages) == [(None, "One"), (None, "Two")]


def test_real_client_can_be_stopped_while_it_connects() -> None:
    async def run() -> str:
        running = Bots(
            CHAT_APPS, lambda: {("discord", 1): TOKEN}, lambda *question: None, lambda bot: None
        )
        await running.start()
        await asyncio.sleep(0)
        status = running.status("discord", 1)
        await running.stop()
        assert running.status("discord", 1) == "Not connected"
        return status

    assert asyncio.run(run()) == "Connecting"


def test_token_that_discord_rejects_is_recognized(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(*args: Any, **options: Any) -> None:
        raise discord.LoginFailure("no")

    monkeypatch.setattr(discord.Client, "start", refuse)
    with pytest.raises(TokenRejected):
        asyncio.run(Bot(1, lambda *question: None).start(TOKEN))


def test_long_messages_are_split_at_spaces() -> None:
    parts = split_message("word " * 1000)
    assert all(0 < len(part) <= 2000 for part in parts)
    assert " ".join(part.strip() for part in parts).split() == ["word"] * 1000


def test_page_shows_the_invite_link(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    link = "https://discord.com/oauth2/authorize?client_id=5&scope=bot&permissions=68608"
    save_token(client)
    eventually(lambda: tokens() == [TOKEN])
    assert "Add the bot to a server" not in client.get("/assistants/1/publish").text
    monkeypatch.setattr(FakeBot, "invite_link", link, raising=False)
    monkeypatch.setattr(FakeBot, "in_no_server", True, raising=False)
    page = client.get("/assistants/1/publish").text
    assert link.replace("&", "&amp;") in page
    assert "The bot is in no server yet" in page
    monkeypatch.setattr(FakeBot, "in_no_server", False)
    page = client.get("/assistants/1/publish").text
    assert "Add the bot to a server" in page
    assert "in no server yet" not in page


def test_real_bot_knows_its_link_and_servers(monkeypatch: pytest.MonkeyPatch) -> None:
    bot = Bot(1, lambda *question: None)
    assert bot.invite_link == ""
    assert not bot.in_no_server  # Not known before it is connected.
    monkeypatch.setattr(Bot, "application_id", 5)
    monkeypatch.setattr(Bot, "is_ready", lambda self: True)
    assert "client_id=5&scope=bot&permissions=68608" in bot.invite_link
    assert bot.in_no_server
    monkeypatch.setattr(Bot, "guilds", [SimpleNamespace(id=9)])
    assert not bot.in_no_server
