import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.sources.github import parse_address
from tests.conftest import Outside, openrouter, wait_for_files
from tests.test_sources import add, found, sync, wait_for_sync

TOKEN = "github_pat_valid"  # noqa: S105
REPOSITORY = "https://github.com/ada/hand.book"
FORM = {
    "address": REPOSITORY,
    "token": TOKEN,
    "interval_hours": "24",
    "auto_process": "on",
    "remove_deleted": "on",
}


class Repository:
    """Stands in for GitHub with one private repository."""

    def __init__(self) -> None:
        self.files = {
            "README.md": "# Welcome\nEveryone has 25 vacation days.",
            "docs/Our travel.txt": "Trains are booked in second class.",
            "docs/logo.png": "picture",
            "main.py": "print()",
        }
        self.special: dict[str, httpx.Response] = {}
        self.mode = "100644"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "openrouter.ai":
            return openrouter(request)
        assert request.url.host == "api.github.com"
        assert request.headers["x-github-api-version"] == "2026-03-10"
        path = request.url.path.removeprefix("/repos/ada/hand.book")
        if path in self.special:
            return self.special[path]
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401 if "authorization" in request.headers else 404)
        if path == "":
            return httpx.Response(200, json={"default_branch": "main"})
        if path == "/git/trees/main":
            assert request.url.params["recursive"] == "1"
            tree: list[dict[str, Any]] = [{"path": "docs", "mode": "040000", "type": "tree"}]
            tree += [
                {"path": name, "mode": self.mode, "type": "blob", "sha": f"{hash(text):x}"}
                for name, text in self.files.items()
            ]
            return httpx.Response(200, json={"tree": tree, "truncated": False})
        for text in self.files.values():
            if path == f"/git/blobs/{hash(text):x}":
                assert request.headers["accept"] == "application/vnd.github.raw+json"
                return httpx.Response(200, text=text)
        return httpx.Response(404)


@pytest.fixture
def repository(outside: Outside) -> Repository:
    repository = Repository()
    outside.reply = repository
    return repository


@pytest.fixture
def github(builder: TestClient, repository: Repository) -> TestClient:
    """An admin with a synced repository, which is the source with the ID 1."""
    add(builder, "github", FORM)
    assert "2 added" in wait_for_sync(builder)
    wait_for_files(builder)
    return builder


def test_changes_show_up_after_the_next_sync(
    github: TestClient, repository: Repository, outside: Outside
) -> None:
    assert "25 vacation days" in found(github, "vacation days")
    page = github.get("/knowledge/1").text
    assert "docs/Our travel.txt" in page and "logo.png" not in page and "main.py" not in page
    assert f'href="{REPOSITORY}/blob/main/' in github.get("/documents/1").text
    assert "ada/hand.book" in github.get("/knowledge/1/sources").text

    outside.requests.clear()
    assert "Nothing changed" in sync(github)
    assert len(outside.requests) == 2

    repository.files["README.md"] = "Everyone has 30 vacation days."
    repository.files["docs/remote.md"] = "Two days a week at home."
    del repository.files["docs/Our travel.txt"]
    assert "1 added, 1 changed, 1 removed" in sync(github)
    everything = found(github, "vacation days, trains and working at home")
    assert "30 vacation days" in everything and "Two days a week" in everything
    assert "second class" not in everything


def test_only_one_folder_is_read(github: TestClient, repository: Repository) -> None:
    form = FORM | {"address": f"{REPOSITORY}/tree/main/docs"}
    # The token could open more than the people who can change this source may see.
    response = github.post("/sources/1", data=form | {"token": ""})
    assert "Enter the API token again" in response.text
    assert github.post("/sources/1", data=form).status_code == 303
    assert "1 removed" in wait_for_sync(github)


def test_links_to_other_files_are_left_out(github: TestClient, repository: Repository) -> None:
    repository.mode = "120000"
    assert "There are no files in this repository" in sync(github)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx.Response(409), "This repository is empty"),
        (httpx.Response(301), "has moved"),
        (httpx.Response(403), "may not read its contents"),
        (httpx.Response(403, headers={"x-ratelimit-remaining": "0"}), "no more requests"),
        (httpx.Response(500), "HTTP 500"),
        (httpx.Response(200, text="[]"), "could not be read"),
        (httpx.Response(200, text=json.dumps({"tree": [{}]})), "could not be read"),
    ],
)
def test_failed_sync_keeps_the_content_and_shows_the_reason(
    github: TestClient, repository: Repository, answer: httpx.Response, reason: str
) -> None:
    repository.special["/git/trees/main"] = answer
    result = sync(github)
    assert "Failed" in result and reason in result
    assert "25 vacation days" in found(github, "vacation days")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"address": "https://example.com/ada/hand.book"}, "Enter the address of a repository"),
        ({"token": "wrong"}, "did not accept the token"),
        ({"token": ""}, "needs a token"),
        ({"token": "two words"}, "Enter the token exactly as GitHub shows it"),
        ({"address": f"{REPOSITORY}/tree/main/none"}, "no files in the folder none"),
    ],
)
def test_repository_that_does_not_work_is_not_added(
    builder: TestClient, repository: Repository, change: dict[str, str], message: str
) -> None:
    response = builder.post("/knowledge/1/sources/new/github", data=FORM | change)
    assert response.status_code == 400
    assert message in response.text


@pytest.mark.parametrize(
    ("address", "parsed"),
    [
        ("https://github.com/ada/hand.book", ("ada/hand.book", "", "")),
        ("https://www.github.com/ada/book.git", ("ada/book", "", "")),
        ("https://github.com/ada/book/tree/v2/a%20b/c/", ("ada/book", "v2", "a b/c")),
        ("https://github.com/ada/..", None),
        ("https://github.com/ada", None),
        ("http://github.com/ada/book", None),
        ("https://github.com@evil.example/ada/book", None),
        ("https://github.com/ada/book/issues", None),
    ],
)
def test_addresses(address: str, parsed: tuple[str, str, str] | None) -> None:
    assert parse_address(address) == parsed
