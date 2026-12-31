from threading import BoundedSemaphore

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ragitup.assistants import places
from tests.conftest import Outside, openrouter
from tests.test_api import QUESTION, Program, program
from tests.test_assistants import chat
from tests.test_comparing import compare

__all__ = ["program"]


def test_answer_holds_one_connection(assistant: TestClient, outside: Outside) -> None:
    """With two for each answer, half as many answers would hold up all pages."""
    assert isinstance(assistant.app, FastAPI)
    pool = assistant.app.state.database
    held = []

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            stats = pool.get_stats()
            held.append(stats["pool_size"] - stats["pool_available"])
        return openrouter(request)

    outside.reply = reply
    chat(assistant, "How many vacation days?")
    assert held == [1]


def test_too_many_questions_are_refused_at_once(
    assistant: TestClient, program: Program, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(places, "_places", BoundedSemaphore(1))
    for _ in range(2):  # Each one makes room for the next, also after a problem.
        assert "html" in chat(assistant, "How many vacation days?")[-1]
        assert "error" in chat(assistant, " ")[-1]
    with places.place():
        assert "Many questions" in chat(assistant, "How many vacation days?")[-1]["error"]
        for stream in (False, True):
            refused = program.ask(QUESTION, stream=stream)
            assert refused.status_code == 429
            assert "Many questions" in refused.json()["error"]["message"]
        assert "Many questions" in compare(assistant, "a", "b")[-1]["error"]
        for path in ("summary", "related"):
            page = assistant.post(f"/search/{path}", data={"question": "leave", "passage": "1"})
            assert "Many questions" in page.text
    assert "html" in chat(assistant, "How many vacation days?")[-1]
