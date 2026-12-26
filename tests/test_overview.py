import httpx
from fastapi.testclient import TestClient

from tests.conftest import Outside


def test_overview_says_when_search_is_running(admin: TestClient) -> None:
    assert "search service is running" in admin.get("/").text


def test_overview_says_when_search_is_not_reachable(admin: TestClient, outside: Outside) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    outside.reply = refuse
    response = admin.get("/")
    assert response.status_code == 200
    assert "not responding" in response.text
