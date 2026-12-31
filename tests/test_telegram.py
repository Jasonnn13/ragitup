import asyncio
import json
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import replace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.assistants.attachments import Upload
from ragitup.config import Config
from ragitup.main import create_app
from ragitup.publishing import bots, telegram_bot
from ragitup.publishing.bots import Conversation
from ragitup.publishing.chat_apps import CHAT_APPS
from ragitup.publishing.telegram_bot import Bot
from ragitup.retrieval.index import Index
from tests.conftest import FORM, Outside, stored_data
from tests.test_assistants import change
from tests.test_attached_files import NETWORK, look_or_answer
from tests.test_discord import eventually
from tests.test_pictures import picture

TOKEN = "123456:telegram-token-for-the-tests"
QUESTION = "How many vacation days?"
ADA = {"id": 1, "is_bot": False}
ME = {"id": 7, "is_bot": True, "username": "helper_bot"}


class Telegram:
    """Stands in for Telegram's servers."""

    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []
        self.sent: list[dict[str, Any]] = []
        self.calls: list[str] = []
        # What reached the assistant.
        self.heard: list[tuple[Conversation | None, str]] = []
        # Answers to give instead of the real ones, by method.
        self.problems: dict[str, list[httpx.Response | Exception]] = {}
        # The content of files, by their ID.
        self.files: dict[str, bytes] = {}

    def write(self, text: str | None, sender: dict[str, Any] = ADA, **more: Any) -> None:
        number = len(self.updates) + 1
        message = {"message_id": number + 100, "from": sender, "chat": {"id": 1, "type": "private"}}
        if text is not None:
            message["text"] = text
        self.updates.append({"update_id": number, "message": message | more})

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.telegram.org"
        if request.url.path.startswith(f"/file/bot{TOKEN}/documents/"):
            self.calls.append("download")
            content = self.files[request.url.path.rpartition("/")[2]]
            return httpx.Response(200 if content else 500, content=content)
        _, bot, method = request.url.path.split("/")
        self.calls.append(method)
        if bot != f"bot{TOKEN}":
            return problem(401, "Unauthorized")
        if self.problems.get(method):
            answer = self.problems[method].pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        values = json.loads(request.content)
        result: Any = True
        if method == "getMe":
            result = ME
        elif method == "getUpdates":
            offset = values["offset"]
            if offset < 0:
                result = self.updates[offset:]
            else:
                result = [item for item in self.updates if item["update_id"] >= offset]
            if not result:
                await asyncio.sleep(0.01)
        elif method == "getFile":
            result = {"file_path": f"documents/{values['file_id']}"}
        elif method == "sendMessage":
            self.sent.append(values)
        # Not json=…, which cannot send half a character.
        return httpx.Response(200, text=json.dumps({"ok": True, "result": result}))

    def texts(self) -> list[str]:
        return [message["text"] for message in self.sent]


def problem(status: int, description: str, **parameters: int) -> httpx.Response:
    body = {"ok": False, "description": description, "parameters": parameters}
    return httpx.Response(status, json=body)


@pytest.fixture
def telegram(monkeypatch: pytest.MonkeyPatch) -> Telegram:
    monkeypatch.setattr(bots, "FIRST_RETRY", 0.01)
    return Telegram()


async def until(check: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 15
    while not check():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.005)


def run(
    telegram: Telegram,
    steps: Callable[[Bot], Awaitable[None]],
    reply: Callable[[str], str] = lambda question: "Yes",
    chosen: set[int] | None = None,
) -> None:
    """Run a bot while the steps happen."""

    def answer(
        assistant_id: int,
        conversation: Conversation | None,
        question: str,
        uploads: Sequence[Upload],
    ) -> tuple[str, Conversation]:
        telegram.heard.append((conversation, question))
        return reply(question), (5, 42)

    async def both() -> None:
        bot = Bot(1, answer, lambda assistant_id: chosen, httpx.MockTransport(telegram))
        running = asyncio.create_task(bot.start(TOKEN))
        try:
            await until(lambda: "Connected" in bot.state_text)
            await steps(bot)
        finally:
            running.cancel()
            await asyncio.wait([running])
            await bot.close()

    asyncio.run(both())


def questions(telegram: Telegram, *messages: dict[str, Any]) -> list[str]:
    """Write messages, and return the questions that reached the assistant."""

    async def steps(bot: Bot) -> None:
        for message in messages:
            telegram.write(**message)
        telegram.write("The end")
        await until(lambda: len(telegram.sent) == len(telegram.heard) and "The end" in heard())

    def heard() -> list[str]:
        return [question for _, question in telegram.heard]

    run(telegram, steps)
    return sorted(set(heard()) - {"The end"})


def test_answers_a_direct_message_and_continues_the_conversation(telegram: Telegram) -> None:
    async def steps(bot: Bot) -> None:
        for count, text in enumerate((QUESTION, "And managers?"), start=1):
            telegram.write(text)
            await until(lambda count=count: len(telegram.sent) == count)  # type: ignore[misc]

    run(telegram, steps)
    assert telegram.heard == [(None, QUESTION), ((5, 42), "And managers?")]
    first = telegram.sent[0]
    assert (first["chat_id"], first["text"]) == (1, "Yes")
    assert first["reply_parameters"]["message_id"] == 101
    assert "sendChatAction" in telegram.calls


GROUP = {"id": -5, "type": "supergroup"}


def test_answers_in_a_group_only_when_it_is_meant(telegram: Telegram) -> None:
    asked: list[dict[str, Any]] = [
        {"text": "@Helper_Bot One?"},
        {"text": "/ask@helper_bot Two?"},
        {"text": "Three?", "reply_to_message": {"from": ME}},
    ]
    ignored: list[dict[str, Any]] = [
        {"text": "Hello all"},
        {"text": "@helper_bot2 Other bot?"},
        {"text": "mail@helper_bot.example"},
        {"text": "No", "reply_to_message": {"from": ADA}},
        {"text": "@helper_bot Loop?", "sender": {"id": 9, "is_bot": True}},
    ]
    heard = questions(telegram, *({"chat": GROUP} | message for message in ignored + asked))
    assert heard == ["One?", "Three?", "Two?"]


def test_opening_the_bot_asks_for_the_greeting(telegram: Telegram) -> None:
    assert questions(telegram, {"text": "/start"}, {"text": "/etc/hosts?"}) == ["", "/etc/hosts?"]


def test_answers_in_the_topic_of_the_question(telegram: Telegram) -> None:
    topic = {"is_topic_message": True, "message_thread_id": 12}
    questions(telegram, {"text": QUESTION} | topic)
    assert telegram.sent[0]["message_thread_id"] == 12


def test_messages_from_while_the_bot_was_off_are_skipped(telegram: Telegram) -> None:
    telegram.write("Old one")
    telegram.write("Old two")
    assert questions(telegram, {"text": QUESTION}) == [QUESTION]


def test_long_answer_is_split(telegram: Telegram) -> None:
    async def steps(bot: Bot) -> None:
        telegram.write(QUESTION)
        await until(lambda: len(telegram.sent) == 3)

    run(telegram, steps, reply=lambda question: "word " * 900)
    assert " ".join(telegram.texts()).split() == ["word"] * 900
    assert all(len(text) <= 4096 for text in telegram.texts())


def test_lost_connection_is_made_again(telegram: Telegram) -> None:
    async def steps(bot: Bot) -> None:
        telegram.problems["getUpdates"] = [httpx.ConnectError("no network")] * 5
        await until(lambda: "Connection lost" in bot.state_text)
        telegram.write(QUESTION)
        await until(lambda: telegram.texts() == ["Yes"])
        assert bot.state_text == "Connected as @helper_bot"

    run(telegram, steps)


def test_second_program_with_the_same_bot_is_explained(telegram: Telegram) -> None:
    async def steps(bot: Bot) -> None:
        telegram.problems["getUpdates"] = [problem(409, "Conflict")] * 5
        await until(lambda: "Another program" in bot.state_text)

    run(telegram, steps)


def test_waits_when_it_sent_too_much(telegram: Telegram) -> None:
    telegram.problems["sendMessage"] = [problem(429, "Too Many Requests", retry_after=0)]
    assert questions(telegram, {"text": QUESTION}) == [QUESTION]
    assert telegram.texts().count("Yes") == 2


def test_blocked_bot_answers_others(telegram: Telegram, caplog: pytest.LogCaptureFixture) -> None:
    async def steps(bot: Bot) -> None:
        telegram.write(QUESTION)
        await until(lambda: "bot was blocked" in caplog.text)
        telegram.write(QUESTION, {"id": 2, "is_bot": False})
        await until(lambda: telegram.texts() == ["Yes"])

    telegram.problems["sendMessage"] = [problem(403, "Forbidden: bot was blocked by the user")]
    run(telegram, steps)
    assert QUESTION not in caplog.text


def test_slow_answer_does_not_hold_up_others(telegram: Telegram) -> None:
    released = threading.Event()

    def reply(question: str) -> str:
        if question == "Slow":
            assert released.wait(5)
        return question

    async def steps(bot: Bot) -> None:
        telegram.write("Slow")
        telegram.write("Fast", {"id": 2, "is_bot": False})
        await until(lambda: telegram.texts() == ["Fast"])
        released.set()
        await until(lambda: telegram.texts() == ["Fast", "Slow"])

    run(telegram, steps, reply)


def test_token_is_never_logged(telegram: Telegram, caplog: pytest.LogCaptureFixture) -> None:
    async def steps(bot: Bot) -> None:
        telegram.write(QUESTION)
        await until(lambda: "could not be sent" in caplog.text)

    caplog.set_level(logging.INFO)
    telegram.problems["sendMessage"] = [httpx.ReadTimeout("slow")]
    run(telegram, steps)
    assert TOKEN not in caplog.text


@pytest.fixture
def client(
    assistant: TestClient, config: Config, outside: Outside, index: Index, telegram: Telegram
) -> Iterator[TestClient]:
    """A published assistant whose bot connects to the stand-in."""

    def create(assistant_id: int, answer: bots.AnswerFunction, chosen: bots.ChosenFunction) -> Bot:
        return Bot(assistant_id, answer, chosen, httpx.MockTransport(telegram))

    apps = {"telegram": replace(CHAT_APPS["telegram"], create=create)}
    app = create_app(config, httpx.MockTransport(outside), index, apps)
    with TestClient(app, follow_redirects=False, cookies=assistant.cookies) as client:
        client.post("/assistants/1/publish/state", data={"action": "publish"})
        yield client


def save_token(client: TestClient, token: str = TOKEN) -> Any:
    form = {"action": "connect", "token": token}
    return client.post("/assistants/1/publish/bots/telegram", data=form)


def page(client: TestClient) -> str:
    return client.get("/assistants/1/publish").text


def test_assistant_answers_in_telegram(
    client: TestClient, telegram: Telegram, config: Config
) -> None:
    assert save_token(client).status_code == 303
    eventually(lambda: "Connected as @helper_bot" in page(client))
    assert TOKEN not in page(client)
    assert TOKEN.encode() not in stored_data(config)
    telegram.write("/start")
    eventually(lambda: len(telegram.sent) == 1)
    telegram.write(QUESTION)
    eventually(lambda: len(telegram.sent) == 2)
    greeting, answer = telegram.texts()
    assert greeting == FORM["greeting"]
    assert answer.endswith("Sources: [1] leave.txt")
    asked = client.get("/assistants/1/questions").text
    assert "Telegram" in asked
    assert "/start" not in asked


def document(name: str, size: int = 10, **more: Any) -> dict[str, Any]:
    return {
        "document": {"file_id": name, "file_name": name, "file_size": size},
        "text": None,
    } | more


def connect(client: TestClient, monkeypatch: pytest.MonkeyPatch, **settings: str) -> None:
    monkeypatch.setattr(telegram_bot, "ALBUM_SECONDS", 0.2)
    change(client, **settings)
    save_token(client)
    eventually(lambda: "Connected as @helper_bot" in page(client))


def test_files_are_used_only_if_the_builder_allows_it(
    client: TestClient, telegram: Telegram, outside: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(client, monkeypatch)
    telegram.files = {"invoice.txt": b"The total is 1,250 euros."}
    telegram.write(**document("invoice.txt", caption="Total?"))
    eventually(lambda: telegram.texts() == ["This assistant does not accept files."])
    assert "getFile" not in telegram.calls

    change(client, allow_files="on")
    telegram.write(**document("invoice.txt", caption="Total?"))
    eventually(lambda: len(telegram.sent) == 2)
    assert "The total is 1,250 euros." in outside.requests[-1].content.decode()
    # Without a question.
    telegram.write(**document("invoice.txt"))
    eventually(lambda: "Write your question" in telegram.texts()[-1])
    assert telegram.calls.count("download") == 1


def test_picture_is_described(
    client: TestClient, telegram: Telegram, outside: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside.reply = look_or_answer()
    connect(client, monkeypatch, allow_files="on", picture_model="1:acme/chat")
    telegram.files = {"large": picture(format="JPEG")}
    sizes = [{"file_id": "small", "file_size": 1}, {"file_id": "large", "file_size": 9}]
    telegram.write(None, photo=sizes, caption="Where is it?")
    eventually(lambda: len(telegram.sent) == 1)
    assert NETWORK in outside.requests[-1].content.decode()


def test_files_of_an_album_belong_together(
    client: TestClient, telegram: Telegram, outside: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(client, monkeypatch, allow_files="on")
    telegram.files = {"a.txt": b"First text.", "b.txt": b"Second text."}
    telegram.write(**document("a.txt", media_group_id="5"))
    telegram.write(**document("b.txt", media_group_id="5", caption="What is written there?"))
    eventually(lambda: len(telegram.sent) == 1)
    asked = outside.requests[-1].content.decode()
    assert "First text." in asked
    assert "Second text." in asked


@pytest.mark.parametrize(
    ("message", "reason", "downloads"),
    [
        (document("a.txt", 11 * 1024**2), "a.txt: the file is larger than 10 MB.", 0),
        (document("huge.txt", 1), "huge.txt: the file is larger than 10 MB.", 1),
        (document("a.exe"), "a.exe: this type of file cannot be read.", 0),
        ({"text": None, "voice": {"file_id": "v"}}, "voice.ogg: this type of file", 0),
        (document("lost.txt"), "lost.txt: the file could not be downloaded.", 1),
    ],
)
def test_unsuitable_file_gets_a_reply_with_the_reason(
    client: TestClient,
    telegram: Telegram,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    message: dict[str, Any],
    reason: str,
    downloads: int,
) -> None:
    connect(client, monkeypatch, allow_files="on")
    telegram.files = {"huge.txt": b"A" * 11 * 1024**2, "lost.txt": b""}
    telegram.write(caption="Total?", **message)
    eventually(lambda: len(telegram.sent) == 1)
    assert reason in telegram.texts()[0]
    assert telegram.calls.count("download") == downloads
    assert TOKEN not in caplog.text


def test_unpublished_assistant_is_silent(client: TestClient, telegram: Telegram) -> None:
    save_token(client)
    eventually(lambda: "Connected as @helper_bot" in page(client))
    client.post("/assistants/1/publish/state", data={"action": "unpublish"})
    bot_was_off = len(telegram.calls)
    telegram.write("/start")
    assert "Off, because the assistant is not published" in page(client)
    assert len(telegram.calls) == bot_was_off
    assert telegram.sent == []


def test_rejected_token_is_explained(client: TestClient) -> None:
    save_token(client, "123456:another-token-for-the-tests")
    eventually(lambda: "Telegram did not accept the token" in page(client))


@pytest.mark.parametrize("token", ["", "123456:short", "1/../../other:" + "a" * 30, "a" * 40])
def test_malformed_token_is_explained(client: TestClient, telegram: Telegram, token: str) -> None:
    response = save_token(client, token)
    assert response.status_code == 400
    assert "exactly as Telegram shows it" in response.text
    assert telegram.calls == []


def test_unknown_chat_app_is_not_found(client: TestClient) -> None:
    form = {"action": "connect", "token": TOKEN}
    assert client.post("/assistants/1/publish/bots/other", data=form).status_code == 404


STRANGER = {"id": 66, "is_bot": False}


def test_only_chosen_people_and_groups_get_answers(telegram: Telegram) -> None:
    async def steps(bot: Bot) -> None:
        stranger = {"id": 66, "type": "private", "first_name": "Eve\ud800", "username": "eve"}
        telegram.write("Let me in", STRANGER, chat=stranger)
        telegram.write("/start", STRANGER, chat=stranger)
        # A chosen person cannot open a group that was not chosen.
        other = {"id": -6, "type": "group", "title": "Other group"}
        telegram.write("@helper_bot And here?", chat=other)
        telegram.write("Not for the bot", chat=GROUP | {"id": -7, "title": "Quiet group"})
        # In a chosen group everyone can ask.
        telegram.write("@helper_bot In the group?", STRANGER, chat=GROUP)
        telegram.write(QUESTION)
        await until(lambda: len(telegram.sent) == 2 and len(bot.refused) == 2)
        assert bot.refused == {66: "Eve? (@eve)", -6: "Other group"}

    run(telegram, steps, chosen={1, -5})
    assert sorted(question for _, question in telegram.heard) == [QUESTION, "In the group?"]
    assert {message["chat_id"] for message in telegram.sent} == {1, -5}
    assert telegram.calls.count("sendChatAction") == 2


def test_only_the_latest_refused_chats_are_remembered(telegram: Telegram) -> None:
    async def steps(bot: Bot) -> None:
        for number in range(1, 26):
            telegram.write("Hello?", chat={"id": number, "type": "private", "first_name": "Eve"})
        await until(lambda: len(telegram.updates) == 25 and 25 in bot.refused)
        assert len(bot.refused) == 20

    run(telegram, steps, chosen=set())
    assert (telegram.heard, telegram.sent) == ([], [])


def test_builder_chooses_who_may_ask(
    client: TestClient, telegram: Telegram, outside: Outside
) -> None:
    def choose(chat: int, action: str) -> int:
        form = {"chat": str(chat), "action": action}
        return client.post("/assistants/1/publish/telegram/chats", data=form).status_code

    save_token(client)
    eventually(lambda: "Connected as @helper_bot" in page(client))
    assert "Asked, but got no answer" not in page(client)
    form = {"action": "save", "only_chosen": "1"}
    assert client.post("/assistants/1/publish/bots/telegram", data=form).status_code == 303
    assert "so the bot answers nobody" in page(client)
    before = len(outside.requests)
    ada = {"id": 1, "type": "private", "first_name": "<b>Ada", "username": "ada"}
    telegram.write(QUESTION, chat=ada)
    eventually(lambda: "&lt;b&gt;Ada (@ada)" in page(client))
    assert telegram.sent == []
    assert len(outside.requests) == before
    assert QUESTION not in client.get("/assistants/1/questions").text

    assert choose(2, "add") == 400  # Never wrote to the bot.
    assert choose(1, "add") == 303
    telegram.write(QUESTION, chat=ada)
    eventually(lambda: len(telegram.sent) == 1)
    # Another token keeps the choice.
    save_token(client)
    assert "&lt;b&gt;Ada (@ada)" in page(client)
    assert choose(1, "remove") == 303
    telegram.write(QUESTION, chat=ada)
    eventually(lambda: "Allow &lt;b&gt;Ada" in page(client))
    assert len(telegram.sent) == 1
