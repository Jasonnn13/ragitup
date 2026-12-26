import httpx
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.main import create_app
from ragitup.retrieval.index import Index
from tests.conftest import ADMIN, Outside


def test_overview_says_when_search_is_running(admin: TestClient) -> None:
    assert "search service is running" in admin.get("/").text


def test_overview_says_when_search_is_not_reachable(
    config: Config, outside: Outside, broken_index: Index
) -> None:
    with TestClient(create_app(config, httpx.MockTransport(outside), broken_index)) as client:
        response = client.post("/setup", data=ADMIN)
    assert response.status_code == 200
    assert "not responding" in response.text


def test_unknown_page_is_explained(visitor: TestClient) -> None:
    response = visitor.get("/nothing-here")
    assert response.status_code == 404
    assert "does not exist" in response.text
