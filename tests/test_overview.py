import re
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.main import create_app
from ragitup.retrieval.index import Index
from tests.conftest import ADMIN, Outside, join, upload
from tests.test_assistants import chat, rate


def test_overview_says_when_search_is_running(admin: TestClient) -> None:
    assert "search service is running" in admin.get("/").text


def test_overview_says_when_search_is_not_reachable(
    config: Config, outside: Outside, broken_index: Index
) -> None:
    with TestClient(create_app(config, httpx.MockTransport(outside), broken_index)) as client:
        response = client.post("/setup", data=ADMIN)
    assert response.status_code == 200
    assert "not responding" in response.text


def test_overview_leads_through_the_setup(builder: TestClient) -> None:
    page = builder.get("/").text
    assert "Four steps" in page
    assert page.count('class="done"') == 2
    assert re.findall(r'aria-label="Start: ([^"]+)"', page) == ["Add files to a knowledge base"]
    assert 'id="ask-any"' not in page


def test_overview_offers_a_question_once_everything_is_set_up(assistant: TestClient) -> None:
    page = assistant.get("/").text
    assert "Four steps" not in page
    assert '<option value="1">HR helper</option>' in page
    assert "Answers from Handbook" in page
    assert "Needs attention" not in page


def test_overview_shows_what_needs_attention(assistant: TestClient) -> None:
    rate(assistant, "/assistants/1/chat", chat(assistant, "How many vacation days?")[-1], "-1")
    chat(assistant, "Quantum physics?")
    upload(assistant, "empty.txt", b" ")
    page = assistant.get("/").text
    assert "empty.txt failed" in page
    assert "1 disliked answer<" in page
    assert "1 unanswered in the last 7 days" in page
    assert "1 failed" in assistant.get("/knowledge").text


@pytest.mark.parametrize(
    ("total", "free", "warned"),
    [(6, 1.9, "1.9 GB are left"), (6, 2.1, None), (1000, 25, "25.0 GB are left"), (1000, 35, None)],
)
def test_admins_are_warned_before_the_disk_is_full(
    builder: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    total: int,
    free: float,
    warned: str | None,
) -> None:
    disk = SimpleNamespace(total=total * 1024**3, free=free * 1024**3)
    monkeypatch.setattr("shutil.disk_usage", lambda folder: disk)
    page = builder.get("/").text
    assert ("almost full" in page) == bool(warned)
    assert not warned or warned in page
    assert "almost full" not in join(builder, "eve").get("/").text


def test_unknown_page_is_explained(visitor: TestClient) -> None:
    response = visitor.get("/nothing-here")
    assert response.status_code == 404
    assert "does not exist" in response.text
