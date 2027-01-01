"""Things that someone deletes while another request still uses them."""

import time
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.db import Connection
from ragitup.knowledge import store
from tests.conftest import Outside, openrouter
from tests.test_api import QUESTION, Program, events, new_key
from tests.test_assistants import chat

FILE = {"files": ("new.txt", b"Some text.")}


@pytest.fixture
def deleted_while_answering(assistant: TestClient, outside: Outside, db: Connection) -> TestClient:
    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            db.execute("DELETE FROM assistant")
        return openrouter(request)

    outside.reply = reply
    return assistant


@pytest.fixture
def deleted_while_uploading(
    builder: TestClient, db: Connection, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    add = store.add_document

    def add_too_late(*values: Any) -> int:
        db.execute("DELETE FROM knowledge_base")
        return add(*values)

    monkeypatch.setattr(store, "add_document", add_too_late)
    return builder


def test_question_to_a_deleted_assistant(
    deleted_while_answering: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    last = chat(deleted_while_answering, "How many vacation days?")[-1]
    assert "was deleted" in last["error"]
    # It is not a fault of the app.
    assert not [record for record in caplog.records if record.levelname == "ERROR"]


@pytest.mark.parametrize("stream", [True, False])
def test_question_of_a_program_to_a_deleted_assistant(
    deleted_while_answering: TestClient, stream: bool
) -> None:
    program = Program(deleted_while_answering, new_key(deleted_while_answering, "/assistants/1"))
    response = program.ask(QUESTION, stream=stream)
    if stream:
        problem = events(response.text)[-1]["error"]
    else:
        assert response.status_code == 404
        problem = response.json()["error"]
    assert "was deleted" in problem["message"]


def test_file_for_a_deleted_knowledge_base(deleted_while_uploading: TestClient) -> None:
    response = deleted_while_uploading.post("/knowledge/1/files", files=FILE)
    assert response.status_code == 404
    assert "It may have been deleted" in response.text


def test_file_of_a_program_for_a_deleted_knowledge_base(
    deleted_while_uploading: TestClient,
) -> None:
    program = Program(deleted_while_uploading, new_key(deleted_while_uploading, "/knowledge/1"))
    response = program.post("/files", files=FILE)
    assert response.status_code == 404
    assert "was deleted" in response.json()["error"]["message"]


def test_run_of_a_deleted_assistant_ends_quietly(
    deleted_while_answering: TestClient, db: Connection, caplog: pytest.LogCaptureFixture
) -> None:
    test = {"question": "How many vacation days?", "expected": "25 days"}
    deleted_while_answering.post("/assistants/1/tests/new", data=test)
    deleted_while_answering.post("/assistants/1/tests/runs")
    deadline = time.monotonic() + 10
    while db.execute("SELECT 1 FROM assistant").fetchone():
        assert time.monotonic() < deadline
        time.sleep(0.05)
    # Waits until the result was handled.
    deleted_while_answering.app.state.tester.stop()  # type: ignore[attr-defined]
    # An error would also let the tests of other assistants wait.
    assert not [record for record in caplog.records if record.levelname == "ERROR"]
