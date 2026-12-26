import httpx
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.main import create_app
from ragitup.retrieval.index import Index
from tests.conftest import ADMIN, Outside, upload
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


def test_unknown_page_is_explained(visitor: TestClient) -> None:
    response = visitor.get("/nothing-here")
    assert response.status_code == 404
    assert "does not exist" in response.text
