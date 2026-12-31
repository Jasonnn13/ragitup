import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import Outside, openrouter
from tests.test_assistants import chat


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
