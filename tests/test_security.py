"""Checks for the OWASP Top 10 that belong to no single feature. See docs/security.md."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ragitup.accounts import store as accounts
from ragitup.api import service as api
from tests.conftest import ADMIN
from tests.test_api import new_key

ROOT = Path(__file__).parent.parent


def test_pages_stay_out_of_the_cache_of_the_browser(admin: TestClient) -> None:
    """Otherwise the next person at a shared computer can go back to them after a sign-out."""
    assert admin.get("/accounts").headers["cache-control"] == "no-store"
    # The page of a published assistant keeps its conversation while someone looks at a source.
    assert admin.get("/chat/unknown").headers["cache-control"] == "no-cache"
    assert "camera=()" in admin.get("/").headers["permissions-policy"]


@pytest.mark.parametrize(
    "password",
    [
        "password12345",
        "Password-Password!",
        "123456789012",
        "aaaaaaaaaaaaaa",
        "abcabcabcabc",
        "1q2w3e4r5t6y",
        "qwertyuiopasdf",
        "ada-2026-ada-2026",
        "RagItUp 2026!!",
    ],
)
def test_passwords_that_are_easy_to_guess_are_refused(visitor: TestClient, password: str) -> None:
    response = visitor.post("/setup", data={**ADMIN, "password": password})
    assert response.status_code == 400
    assert "easy to guess" in response.text


def test_unexpected_problems_reveal_nothing(
    builder: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise RuntimeError("password=hunter2")

    key = new_key(builder, "/knowledge/1")
    browser = TestClient(builder.app, raise_server_exceptions=False, cookies=dict(builder.cookies))
    monkeypatch.setattr(accounts, "list_accounts", fail)
    page = browser.get("/accounts")
    assert page.status_code == 500
    assert "Something unexpected went wrong" in page.text and "hunter2" not in page.text
    assert "default-src" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"

    monkeypatch.setattr(api, "check_key", fail)
    answer = browser.get("/api/v1/files", headers={"authorization": f"Bearer {key}"})
    assert answer.status_code == 500
    assert answer.json()["error"]["type"] == "server_error" and "hunter2" not in answer.text
