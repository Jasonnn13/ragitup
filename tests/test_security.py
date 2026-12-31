"""Checks for the OWASP Top 10 that belong to no single feature. See docs/security.md."""

import json
import logging
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ragitup.accounts import store as accounts
from ragitup.api import service as api
from tests.conftest import ADMIN, KEY, join
from tests.test_api import new_key

ROOT = Path(__file__).parent.parent


def test_pages_stay_out_of_the_cache_of_the_browser(admin: TestClient) -> None:
    """Otherwise the next person at a shared computer can go back to them after a sign-out."""
    assert admin.get("/accounts").headers["cache-control"] == "no-store"
    # The page of a published assistant keeps its conversation while someone looks at a source.
    assert admin.get("/chat/unknown").headers["cache-control"] == "no-cache"
    assert "camera=()" in admin.get("/").headers["permissions-policy"]


def test_cookie_is_only_sent_encrypted_when_the_app_is_reached_that_way(admin: TestClient) -> None:
    for address, secure in (("http://testserver", False), ("https://testserver", True)):
        response = TestClient(admin.app, address, follow_redirects=False).post("/login", data=ADMIN)
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=lax" in cookie
        assert ("Secure" in cookie) is secure
    # Without this, the app behind an HTTPS proxy takes every request for an unencrypted one.
    assert 'FORWARDED_ALLOW_IPS: "*"' in (ROOT / "docker-compose.yml").read_text("utf-8")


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


def test_names_are_shown_as_text_and_never_run(builder: TestClient) -> None:
    name = """"><img src=x onerror=alert(1)>'; DROP TABLE account; -- {{ 7 * 7 }}"""
    assert builder.post("/knowledge/1/settings", data={"name": name}).status_code in {303, 400}
    assert builder.post("/knowledge", data={"name": name}).status_code == 303
    for path in ("/knowledge", "/knowledge/2", "/knowledge/2/settings", "/assistants/new"):
        page = builder.get(path)
        assert page.status_code == 200
        assert "&lt;img src=x" in page.text and "{{ 7 * 7 }}" in page.text
        assert "<img src=x" not in page.text


def records(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str, dict[str, Any]]]:
    """Return the level, the event and the details of what the app recorded since the last call."""
    found = []
    for item in caplog.records:
        if item.name == "ragitup.audit":
            event, details = item.getMessage().split(" ", 1)
            found.append((item.levelname, event, json.loads(details)))
    caplog.clear()
    return found


def test_sign_ins_are_recorded(admin: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, "ragitup")
    admin.post("/login", data=ADMIN)
    assert ("INFO", "sign_in", {"account": 1}) in records(caplog)
    # People type their password in the wrong field, so an unknown name is not recorded.
    admin.post("/login", data={"username": "my secret password", "password": "x"})
    assert "my secret" not in caplog.text
    assert ("WARNING", "sign_in_failed", {"account": None}) in records(caplog)
    for _ in range(6):
        admin.post("/login", data={**ADMIN, "password": "wrong"})
    found = records(caplog)
    assert found.count(("WARNING", "sign_in_failed", {"account": 1})) == 5
    assert ("WARNING", "sign_in_paused", {"account": 1}) in found


def test_changes_and_refused_requests_are_recorded(
    builder: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    ben = join(builder, "Ben")
    caplog.set_level(logging.INFO, "ragitup")
    builder.post("/accounts/2", data={"action": "admin"})
    change = {"method": "POST", "path": "/accounts/2", "status": 303, "account": 1, "key": None}
    assert records(caplog) == [("INFO", "change", change)]

    builder.post("/accounts/2", data={"action": "builder"})
    records(caplog)
    ben.get("/backup")
    refused = {"method": "GET", "path": "/backup", "status": 403, "account": 2, "key": None}
    assert records(caplog) == [("WARNING", "refused", refused)]

    secret = new_key(builder, "/knowledge/1")
    program = TestClient(builder.app)
    program.get("/api/v1/files", headers={"authorization": f"Bearer {secret}x"})
    program.request("DELETE", "/api/v1/files/7", headers={"authorization": f"Bearer {secret}"})
    builder.post("/accounts", headers={"Origin": "http://evil.example"})
    # A line break in an address must not look like another entry.
    builder.post("/knowledge/1%0A2026-01-01 INFO sign_in", headers={"Origin": "null"})
    assert secret not in caplog.text and KEY not in caplog.text
    assert all("\n" not in item.getMessage() for item in caplog.records)
    found = [(event, d["status"], d["key"]) for _, event, d in records(caplog)]
    assert found == [
        ("change", 200, None),
        ("refused", 401, None),
        ("change", 404, 1),
        ("refused", 403, None),
        ("refused", 403, None),
    ]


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


def test_every_step_of_github_is_pinned() -> None:
    """A tag can be moved to other code, the hash of a commit cannot."""
    for file in (ROOT / ".github/workflows").glob("*.yml"):
        for used in re.findall(r"uses: (\S+)", file.read_text("utf-8")):
            assert re.search(r"@[0-9a-f]{40}$", used), f"{file.name}: {used}"
