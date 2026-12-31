import base64
import json
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.db import Connection, single
from tests.conftest import FORM, LEAVE, Outside, join, stored_data, wait_for_files
from tests.test_assistants import change, says
from tests.test_attached_files import NETWORK, look_or_answer
from tests.test_pictures import picture
from tests.test_sharing import share_base

QUESTION = [{"role": "user", "content": "How many vacation days?"}]


def new_key(client: TestClient, path: str, **fields: str) -> str:
    response = client.post(f"{path}/api", data={"name": "Intranet"} | fields)
    assert response.status_code == 200, response.text
    return str(re.findall(r"ragitup_[\w-]+", response.text)[0])


class Program:
    """Uses the API with a key and without the cookies of a browser."""

    def __init__(self, client: TestClient, key: str) -> None:
        self.client = TestClient(client.app, follow_redirects=False)
        self.client.headers["authorization"] = f"Bearer {key}"

    def ask(self, messages: list[Any], **more: Any) -> Any:
        return self.client.post("/api/v1/chat/completions", json={"messages": messages} | more)

    def __getattr__(self, name: str) -> Any:
        method = getattr(self.client, name)
        return lambda path, **more: method(f"/api/v1{path}", **more)


@pytest.fixture
def program(assistant: TestClient) -> Program:
    """Has a key for the assistant with the ID 1."""
    return Program(assistant, new_key(assistant, "/assistants/1"))


@pytest.fixture
def reader(builder: TestClient) -> Program:
    """Has a key for the knowledge base with the ID 1."""
    return Program(builder, new_key(builder, "/knowledge/1"))


def events(text: str) -> list[Any]:
    lines = [line.removeprefix("data: ") for line in text.split("\n\n") if line]
    return [line if line == "[DONE]" else json.loads(line) for line in lines]


def test_answer_with_sources(program: Program, assistant: TestClient) -> None:
    answer = program.ask(QUESTION, model="gpt", temperature=2).json()
    assert answer["object"] == "chat.completion"
    assert answer["model"] == "HR helper"
    [choice] = answer["choices"]
    assert choice["message"] == {"role": "assistant", "content": "Yes [1]."}
    assert choice["finish_reason"] == "stop"
    source = {"number": 1, "document": "leave.txt", "text": LEAVE.decode(), "url": ""}
    assert answer["sources"] == [source]
    page = assistant.get("/assistants/1/questions").text
    assert "How many vacation days?" in page
    assert "UTC, API" in page


def test_streamed_answer(program: Program) -> None:
    response = program.ask(QUESTION, stream=True)
    assert response.headers["content-type"].startswith("text/event-stream")
    *pieces, last, done = events(response.text)
    assert done == "[DONE]"
    assert pieces[0]["choices"][0]["delta"]["role"] == "assistant"
    text = "".join(piece["choices"][0]["delta"]["content"] for piece in pieces)
    assert text == "Yes [1]."
    assert last["choices"][0]["finish_reason"] == "stop"
    assert last["sources"][0]["document"] == "leave.txt"
    assert {piece["id"] for piece in [*pieces, last]} == {last["id"]}


@pytest.mark.parametrize("stream", [True, False])
def test_reply_when_nothing_is_found(program: Program, stream: bool) -> None:
    response = program.ask([{"role": "user", "content": "Zebra?"}], stream=stream)
    reply = str(FORM["empty_reply"])
    if stream:
        first, last, _ = events(response.text)
        assert first["choices"][0]["delta"]["content"] == reply
        assert last["sources"] == []
    else:
        assert response.json()["choices"][0]["message"]["content"] == reply


def test_earlier_messages_are_used(
    program: Program, assistant: TestClient, outside: Outside
) -> None:
    change(assistant, multi_turn="")
    outside.requests.clear()
    earlier = [
        {"role": "system", "content": "Talk like a pirate."},
        {"role": "user", "content": "Who gets vacation days?"},
        {"role": "assistant", "content": "Everybody."},
    ]
    parts = [{"type": "text", "text": "How many vacation days?"}]
    assert program.ask([*earlier, {"role": "user", "content": parts}]).status_code == 200
    chats = [r for r in outside.requests if r.url.path.endswith("/completions")]
    messages = json.loads(chats[-1].content)["messages"]
    assert [message["content"] for message in messages[1:]] == [
        "Who gets vacation days?",
        "Everybody.",
        "How many vacation days?",
    ]
    assert "pirate" not in chats[-1].content.decode()


def test_long_earlier_messages_are_cut(
    program: Program, assistant: TestClient, outside: Outside
) -> None:
    change(assistant, multi_turn="")
    earlier = [
        {"role": "user", "content": "x" * 9000},
        {"role": "assistant", "content": "y" * 90_000},
    ]
    assert program.ask([*earlier, *QUESTION]).status_code == 200
    messages = json.loads(outside.requests[-1].content)["messages"]
    assert [len(message["content"]) for message in messages[1:3]] == [2000, 20_000]


@pytest.mark.parametrize(
    ("messages", "problem"),
    [
        ([], "messages"),
        ([{"role": "assistant", "content": "Hi"}], "last message"),
        ([{"role": "user", "content": " "}], "Enter a question"),
        ([{"role": "user", "content": "x" * 3000}], "Enter a question"),
        ([{"role": "user", "content": [{"type": "input_audio"}]}], "Only text"),
    ],
)
@pytest.mark.parametrize("stream", [True, False])
def test_bad_requests_are_explained(
    program: Program, messages: list[Any], problem: str, stream: bool
) -> None:
    response = program.ask(messages, stream=stream)
    assert response.status_code == 400
    assert problem in response.json()["error"]["message"]


def with_part(part: dict[str, Any]) -> list[Any]:
    return [{"role": "user", "content": [{"type": "text", "text": "Total?"}, part]}]


def file_part(name: str, content: bytes, header: str = "data:text/plain;base64,") -> dict[str, Any]:
    data = header + base64.b64encode(content).decode()
    return {"type": "file", "file": {"filename": name, "file_data": data}}


INVOICE = file_part("invoice.txt", b"The total is 1,250 euros.")


@pytest.mark.parametrize("stream", [True, False])
def test_files_are_used_only_if_the_builder_allows_it(
    program: Program, assistant: TestClient, outside: Outside, stream: bool
) -> None:
    refused = program.ask(with_part(INVOICE), stream=stream)
    assert refused.status_code == 400
    assert "does not accept files" in refused.json()["error"]["message"]
    assert "file_data" not in assistant.get("/assistants/1/api").text
    change(assistant, allow_files="on", multi_turn="")
    assert "file_data" in assistant.get("/assistants/1/api").text
    # Programs send the whole conversation again.
    follow_up = [*with_part(INVOICE), {"role": "assistant", "content": "1,250"}, *QUESTION]
    for messages in (with_part(INVOICE), follow_up):
        answer = program.ask(messages, stream=stream)
        assert answer.status_code == 200
        assert "The total is 1,250 euros." in outside.requests[-1].content.decode()
        last = events(answer.text)[-2] if stream else answer.json()
        assert last["files_in_part"] is False


def test_picture_is_described(program: Program, assistant: TestClient, outside: Outside) -> None:
    outside.reply = look_or_answer()
    change(assistant, allow_files="on", picture_model="1:acme/chat")
    url = "data:image/png;base64," + base64.b64encode(picture()).decode()
    part = {"type": "image_url", "image_url": {"url": url}}
    assert program.ask(with_part(part)).status_code == 200
    assert NETWORK in outside.requests[-1].content.decode()


@pytest.mark.parametrize(
    ("part", "problem"),
    [
        (file_part("a.exe", b"A"), "a.exe: this type of file"),
        (file_part("", b"A"), "filename"),
        (file_part("a.txt", b""), "filename"),
        (file_part("a.txt", b"A", "https://example.com/,"), "filename"),
        (file_part("a.txt", b"A", "%"), "not valid Base64"),
        (file_part("a.txt", b"A" * 11 * 1024**2, ""), "larger than 10 MB"),
        ({"type": "file", "file": {"file_id": "file-1"}}, "filename"),
        ({"type": "image_url", "image_url": {"url": "http://localhost/a.png"}}, "not its address"),
        ({"type": "image_url"}, "not its address"),
    ],
)
def test_unsuitable_file_is_refused_with_the_reason(
    program: Program, assistant: TestClient, outside: Outside, part: dict[str, Any], problem: str
) -> None:
    change(assistant, allow_files="on")
    outside.requests.clear()
    response = program.ask(with_part(part))
    assert response.status_code == 400
    assert problem in response.json()["error"]["message"]
    assert outside.requests == []


def test_large_request_needs_a_key_and_an_assistant_that_accepts_files(
    program: Program, assistant: TestClient
) -> None:
    large = with_part(file_part("a.txt", b"A" * 2 * 1024**2))
    assert program.ask(large).status_code == 413
    stranger = Program(assistant, "ragitup_wrong")
    assert stranger.ask(large).status_code == 401


@pytest.mark.parametrize("stream", [True, False])
def test_problem_with_the_model_gets_a_status(
    program: Program, outside: Outside, stream: bool
) -> None:
    outside.reply = lambda request: httpx.Response(500, text="secret words")
    response = program.ask(QUESTION, stream=stream)
    assert response.status_code == 503
    assert response.json()["error"]["type"] == "server_error"
    assert "secret" not in response.text


def test_problem_halfway_is_sent_as_an_event(
    program: Program, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any, **more: Any) -> Any:
        yield "Half"
        raise RuntimeError("secret words")

    monkeypatch.setattr("ragitup.assistants.service.ask", broken)
    response = program.ask(QUESTION, stream=True)
    first, last = events(response.text)
    assert first["choices"][0]["delta"]["content"] == "Half"
    assert last["error"]["type"] == "server_error"
    assert "secret" not in response.text


def test_model_list(program: Program) -> None:
    assert [model["id"] for model in program.get("/models").json()["data"]] == ["HR helper"]


def test_file_that_is_added_is_found(reader: Program, builder: TestClient) -> None:
    files = [("files", ("leave.txt", LEAVE)), ("files", ("bad.exe", b"x"))]
    response = reader.post("/files", files=files)
    assert response.status_code == 201
    [added] = response.json()["files"]
    assert "bad.exe" in response.json()["problems"][0]
    wait_for_files(builder)
    expected = {"id": 1, "name": "leave.txt", "size": len(LEAVE), "status": "ready", "message": ""}
    assert added["id"] == 1
    assert reader.get("/files/1").json() == expected
    assert reader.get("/files").json() == {"files": [expected], "page": 1, "pages": 1}
    [passage] = reader.post("/search", json={"question": "vacation days"}).json()["passages"]
    assert passage["text"] == LEAVE.decode()
    assert (passage["file"], passage["file_id"]) == ("leave.txt", 1)
    assert 0 < passage["score"] <= 1
    strict = {"question": "vacation days", "threshold": 100, "keyword_weight": 0}
    assert reader.post("/search", json=strict).json() == {"passages": []}
    assert reader.delete("/files/1").status_code == 204
    assert reader.get("/files/1").status_code == 404
    assert reader.post("/search", json={"question": "vacation days"}).json() == {"passages": []}


@pytest.mark.parametrize(
    ("path", "more", "problem"),
    [
        ("/search", {"json": {}}, "question"),
        ("/search", {"json": {"question": ""}}, "1 to 2,000"),
        ("/search", {"json": {"question": "a", "threshold": 101}}, "Lowest score"),
        ("/search", {"content": b"{"}, "JSON"),
        ("/files", {"files": [("files", ("bad.exe", b"x"))]}, "bad.exe"),
        ("/files", {"json": {}}, "at least one file"),
    ],
)
def test_bad_requests_about_knowledge_are_explained(
    reader: Program, path: str, more: dict[str, Any], problem: str
) -> None:
    response = reader.post(path, **more)
    assert response.status_code == 400
    assert problem in response.json()["error"]["message"]


def test_key_opens_nothing_else(assistant: TestClient, program: Program) -> None:
    other = {"name": "Travel"}
    assert assistant.post("/knowledge", data=other).status_code == 303
    reader = Program(assistant, new_key(assistant, "/knowledge/2"))
    # Document 1 belongs to the first knowledge base.
    assert reader.get("/files").json()["files"] == []
    assert reader.get("/files/1").status_code == 404
    assert reader.delete("/files/1").status_code == 404
    assert reader.post("/search", json={"question": "vacation days"}).json() == {"passages": []}
    assert reader.ask(QUESTION).status_code == 403
    assert reader.get("/models").status_code == 403
    assert program.get("/files").status_code == 403
    assert program.delete("/files/1").status_code == 403
    assert program.post("/search", json={"question": "vacation"}).status_code == 403
    assert program.post("/files", files={"files": ("a.txt", b"a")}).status_code == 403
    # Neither a cookie nor a key opens the other side.
    assert program.client.get("/assistants/1").headers["location"] == "/login"
    assert assistant.get("/api/v1/models").status_code == 401


@pytest.mark.parametrize("header", ["", "Bearer", "Bearer x", "Basic x", "Bearer ragitup_\u00e4"])
def test_wrong_key(assistant: TestClient, header: str) -> None:
    headers = {"authorization": header.encode("latin-1")} if header else {}
    for method, path in (
        ("GET", "/models"),
        ("POST", "/chat/completions"),
        ("POST", "/search"),
        ("GET", "/files"),
        ("POST", "/files"),
        ("GET", "/files/1"),
        ("DELETE", "/files/1"),
    ):
        client = TestClient(assistant.app)
        response = client.request(method, f"/api/v1{path}", headers=headers)  # type: ignore[arg-type]
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "invalid_api_key"


def test_unknown_address_answers_with_json(program: Program) -> None:
    assert program.get("/nothing").json()["error"]["type"] == "invalid_request_error"
    assert program.delete("/models").status_code == 405


def test_key_is_shown_once_and_not_stored(
    assistant: TestClient, config: Config, db: Connection
) -> None:
    key = new_key(assistant, "/assistants/1")
    assert key.encode() not in stored_data(config)
    page = assistant.get("/assistants/1/api").text
    assert key not in page
    assert f"Ends in {key[-4:]}" in page
    assert "Not used yet" in page
    assert Program(assistant, key).ask(QUESTION).status_code == 200
    assert "Last used on" in assistant.get("/assistants/1/api").text
    assert single(db, "SELECT count(*) AS count FROM api_key")["count"] == 1


def test_key_ends(assistant: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    today = datetime.now(UTC).date()
    for day in (str(today - timedelta(days=1)), "tomorrow", "9999-12-31"):
        response = assistant.post("/assistants/1/api", data={"name": "a", "last_day": day})
        assert response.status_code == 400, day
    program = Program(assistant, new_key(assistant, "/assistants/1", last_day=str(today)))
    assert program.get("/models").status_code == 200
    assert f"Works until {today}" in assistant.get("/assistants/1/api").text
    later = time.time() + 86400
    monkeypatch.setattr(time, "time", lambda: later)
    assert program.get("/models").status_code == 401
    assert "Ended" in assistant.get("/assistants/1/api").text


def test_revoked_key(assistant: TestClient, program: Program) -> None:
    assert assistant.post("/assistants/1/api/1/delete").status_code == 303
    assert program.get("/models").status_code == 401
    assert assistant.post("/assistants/1/api/1/delete").status_code == 404


def test_account_page_lists_the_keys_that_work(assistant: TestClient) -> None:
    share_base(assistant, "public")
    ben = join(assistant, "Ben")
    new_key(ben, "/knowledge/1", name="Bens script")
    new_key(assistant, "/assistants/1")
    page = ben.get("/account").text
    assert "Bens script" in page and 'href="/knowledge/1/api"' in page
    assert "Intranet" not in page
    # The name of what became private is not shown to others.
    share_base(assistant, "private")
    assert "Bens script" not in ben.get("/account").text
    assert 'href="/assistants/1/api"' in assistant.get("/account").text


def test_key_ends_with_the_access_of_its_creator(assistant: TestClient) -> None:
    share_base(assistant, "public")
    change(assistant, sharing="public")
    ben = join(assistant, "Ben")
    mine = Program(assistant, new_key(assistant, "/assistants/1"))
    his = Program(ben, new_key(ben, "/assistants/1"))
    base = Program(ben, new_key(ben, "/knowledge/1"))
    # Only the owner and the creator can revoke a key.
    assert ben.post("/assistants/1/api/1/delete").status_code == 403
    assert ben.get("/assistants/1/api").text.count("Revoke") == 1
    assert assistant.get("/assistants/1/api").text.count("Revoke") == 2

    def works() -> list[bool]:
        paths = ((mine, "/models"), (his, "/models"), (base, "/files"))
        return [who.get(path).status_code == 200 for who, path in paths]

    assert works() == [True, True, True]
    assistant.post("/accounts/2", data={"action": "off"})
    assert works() == [True, False, False]
    assistant.post("/accounts/2", data={"action": "on"})
    assert works() == [True, True, True]
    change(assistant, sharing="private")
    assert works() == [True, False, True]
    share_base(assistant, "private")
    assert works() == [True, False, False]
    share_base(assistant, "public")
    assistant.post("/accounts/2/delete")
    assert works() == [True, False, False]


def test_answer_model_text_is_escaped_as_json(program: Program, outside: Outside) -> None:
    outside.reply = says('Say "hi"\n\ndata: [DONE]\n\n', "é [1].")
    *pieces, _, _ = events(program.ask(QUESTION, stream=True).text)
    text = "".join(piece["choices"][0]["delta"]["content"] for piece in pieces)
    assert text.startswith('Say "hi"\n\ndata: [DONE]')
