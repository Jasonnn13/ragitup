"""Rules that hold for every page."""

import re
from itertools import pairwise

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from ragitup.web import PACKAGE
from tests.test_sharing import content

__all__ = ["content"]


def pages(client: TestClient) -> dict[str, str]:
    """Return every whole page that opens without a choice in its address."""
    assert isinstance(client.app, FastAPI)
    found = {}
    for route in iter_route_contexts(client.app.routes):
        if "GET" in (route.methods or ()):
            path = str(route.path).replace("{kind}", "sitemap")
            path = re.sub(r"{\w+}", "1", path)
            answer = client.get(path)
            if answer.status_code == 200 and "<html" in answer.text:
                found[path] = answer.text
    return found


@pytest.mark.parametrize("filled", [False, True])
def test_headings_have_no_gaps(filled: bool, request: pytest.FixtureRequest) -> None:
    client = request.getfixturevalue("content" if filled else "admin")
    opened = pages(client)
    assert len(opened) > (25 if filled else 8), list(opened)
    wrong = {}
    for path, page in opened.items():
        levels = [int(level) for level in re.findall(r"<h([1-6])", page)]
        gaps = any(level > before + 1 for before, level in pairwise([0, *levels]))
        if gaps or levels.count(1) != 1:
            wrong[path] = levels
    assert wrong == {}


@pytest.mark.parametrize(
    ("method", "path", "status"),
    [
        # The address after a refused form. Browsers open it again when they restore their tabs.
        ("GET", "/models/defaults", 405),
        ("GET", "/knowledge/abc", 404),
        ("GET", "/files?page=abc", 404),
        ("POST", "/assistants/1/publish/state", 400),
        ("GET", "/nothing-here", 404),
    ],
)
def test_wrong_addresses_lead_back(
    assistant: TestClient, method: str, path: str, status: int
) -> None:
    response = assistant.request(method, path)
    assert response.status_code == status
    assert 'href="/"' in response.text
    assert response.headers["content-type"].startswith("text/html")


def test_scripts_wait_for_events_that_htmx_sends() -> None:
    static = PACKAGE / "static"
    sent = (static / "htmx.min.js").read_text(encoding="utf-8")
    names = {
        name
        for script in static.glob("*.js")
        if script.name != "htmx.min.js"
        for name in re.findall(r"\"(htmx:[a-z:]+)\"", script.read_text(encoding="utf-8"))
    }
    assert names
    assert [name for name in names if f'"{name}"' not in sent] == []
