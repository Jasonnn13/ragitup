"""Tests of websites whose pages are found by following links."""

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.sources.origin import MAX_FAILURES_IN_A_ROW
from tests.conftest import Outside, wait_for_files
from tests.test_sources import LINKS, SITE, SITE_IP, World, add, found, sync, wait_for_sync, world

__all__ = ["world"]


def page(text: str, *links: str) -> httpx.Response:
    menu = "".join(f'<a href="{link}">Link</a>' for link in links)
    return httpx.Response(200, html=f"<title>{text}</title><nav>{menu}</nav><p>{text}</p>")


@pytest.fixture
def linked(builder: TestClient, world: World) -> TestClient:
    """An admin with a synced website of three pages, which is the source with the ID 1."""
    world.pages = {
        "/": page("Welcome to us.", "/leave", "/#top"),
        "/leave": page("Everyone has 25 vacation days.", "travel", "/"),
        "/travel": page("Trains are booked in second class.", "/leave?"),
    }
    add(builder, "links", LINKS)
    assert "3 added" in wait_for_sync(builder)
    wait_for_files(builder)
    return builder


def names(client: TestClient) -> set[str]:
    """Return the addresses of the synced pages."""
    addresses = set()
    for number in range(1, 30):
        text = client.get(f"/documents/{number}").text
        addresses |= {part.split('"')[0] for part in text.split(f'href="{SITE}')[1:]}
    return addresses


def requested(outside: Outside) -> list[str]:
    return [r.url.path for r in outside.requests if r.url.host != "openrouter.ai"]


def test_changes_show_up_after_the_next_sync(linked: TestClient, world: World) -> None:
    assert "25 vacation days" in found(linked, "vacation days")
    world.pages["/"] = page("Welcome to us.", "/leave", "/remote")
    world.pages["/leave"] = page("Everyone has 30 vacation days.")
    world.pages["/remote"] = page("Two days a week at home.")
    del world.pages["/travel"]
    assert "1 added, 1 changed, 1 removed" in sync(linked)
    everything = found(linked, "vacation days, trains and working at home")
    assert "30 vacation days" in everything and "Two days a week" in everything
    assert "second class" not in everything
    assert "Nothing changed" in sync(linked)


def test_each_page_is_loaded_once(linked: TestClient, outside: Outside) -> None:
    outside.requests.clear()
    sync(linked)
    assert requested(outside) == ["/robots.txt", "/", "/leave", "/travel"]


def test_page_without_a_link_is_kept_while_it_exists(linked: TestClient, world: World) -> None:
    # A page in the middle that is broken for a moment looks the same.
    world.pages["/leave"] = httpx.Response(500)
    result = sync(linked)
    assert "1 could not be read" in result and "removed" not in result
    assert "second class" in found(linked, "trains")


def test_links_never_lead_away_from_the_website(
    builder: TestClient, world: World, outside: Outside
) -> None:
    away = ["https://other.example.org/", "http://127.0.0.1:6333/", "//evil.example.org/x"]
    away += ["https://www.example.com:8443/", "https://user@www.example.com/", "http://[broken"]
    away += ["mailto:ada@example.com", "javascript:alert(1)", "/report.pdf", "/moved"]
    world.pages = {
        "/": page("Welcome.", *away, f"http://www.example.com/leave#{'x'}"),
        "/leave": page("Leave."),
        "/moved": httpx.Response(302, headers={"Location": "https://other.example.org/"}),
    }
    add(builder, "links", LINKS)
    result = wait_for_sync(builder)
    assert "2 added, 1 could not be read" in result and "a different website" in result
    assert {r.url.host for r in outside.requests} <= {"openrouter.ai", SITE_IP}
    assert set(requested(outside)) == {"/robots.txt", "/", "/moved", "/leave"}


def test_the_limit_is_never_passed(builder: TestClient, world: World, outside: Outside) -> None:
    numbers = range(1, 20)
    world.pages = {"/": page("Welcome.", *[f"/{n}" for n in numbers])}
    world.pages |= {f"/{n}": page(f"Page {n}.", f"/{n + 100}") for n in numbers}
    add(builder, "links", LINKS | {"page_limit": "5"})
    result = wait_for_sync(builder)
    assert "5 added" in result and "more pages than the limit of 5." in result
    assert names(builder) == {"/", "/1", "/2", "/3", "/4"}

    # Other pages come first now. The ones that no longer fit make room for them.
    world.pages["/"] = page("Welcome.", "/9", "/8", "/1", "/2", "/3", "/4")
    assert "2 added, 2 removed" in sync(builder)
    assert names(builder) == {"/", "/9", "/8", "/1", "/2"}

    assert builder.post("/sources/1", data=LINKS | {"page_limit": "2"}).status_code == 303
    assert "3 removed" in wait_for_sync(builder)
    assert names(builder) == {"/", "/9"}


def test_links_without_end_are_not_followed_forever(
    builder: TestClient, world: World, outside: Outside
) -> None:
    calendar = {f"/day-{n}": page("Nothing on this day.", f"/day-{n + 1}") for n in range(100)}
    world.pages = {"/": page("Welcome.", "/day-0")} | calendar
    add(builder, "links", LINKS | {"page_limit": "10"})
    assert "2 added" in wait_for_sync(builder)
    assert len(requested(outside)) < 40


def test_one_page_at_several_addresses_is_read_once(builder: TestClient, world: World) -> None:
    world.pages = {
        "/": page("Welcome.", "/a", "/b", "/old", "/%61", "https://example.com/a", "/new/"),
        "/a": page("Same text."),
        "/b": page("Same text."),
        "/old": httpx.Response(301, headers={"Location": "/new/"}),
        "/new/": page("Moved here."),
    }
    add(builder, "links", LINKS)
    assert "3 added" in wait_for_sync(builder)
    assert names(builder) == {"/", "/a", "/new/"}


def test_pages_are_loaded_twice_instead_of_filling_the_memory(
    builder: TestClient, world: World, outside: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ragitup.sources.links.MAX_KEPT_CHARACTERS", 20)
    world.pages = {"/": page("Welcome.", "/a"), "/a": page("A" * 20)}
    add(builder, "links", LINKS)
    assert "2 added" in wait_for_sync(builder)
    assert requested(outside)[-1] == "/a" and requested(outside).count("/a") == 2


def test_only_the_chosen_part_is_read(builder: TestClient, world: World, outside: Outside) -> None:
    world.pages = {
        "/": page("Welcome.", "/help/a", "/shop"),
        "/help/a": page("Help A.", "/help/b", "/shop"),
        "/help/b": page("Help B."),
    }
    add(builder, "links", LINKS | {"scope": f"{SITE}/help/"})
    assert "2 added" in wait_for_sync(builder)
    assert "/shop" not in requested(outside)


def test_robots_txt_is_respected(builder: TestClient, world: World, outside: Outside) -> None:
    world.pages = {"/": page("Welcome.", "/a", "/private/b"), "/a": page("A.")}
    rules = "User-agent: *\nDisallow: /private/"
    world.special["/robots.txt"] = httpx.Response(200, text=rules)
    add(builder, "links", LINKS)
    assert "2 added" in wait_for_sync(builder)
    assert "/private/b" not in requested(outside)

    world.special["/robots.txt"] = httpx.Response(200, text="User-agent: *\nDisallow: /")
    assert "does not want programs to read" in sync(builder)
    assert "Welcome" in found(builder, "welcome")


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx.Response(500), "HTTP 500"),
        (httpx.Response(404), "There is no page at"),
        (page(""), "No pages with text"),
        (httpx.Response(200, content=b"%PDF", headers={"Content-Type": "application/pdf"}), "No"),
    ],
)
def test_broken_first_page_removes_nothing(
    linked: TestClient, world: World, answer: httpx.Response, reason: str
) -> None:
    world.pages["/"] = answer
    result = sync(linked)
    assert "Failed" in result and reason in result
    assert "25 vacation days" in found(linked, "vacation days")


def test_broken_website_is_not_asked_for_every_page(
    linked: TestClient, world: World, outside: Outside
) -> None:
    broken = [f"/broken-{number}" for number in range(MAX_FAILURES_IN_A_ROW + 20)]
    world.pages = {"/": page("Welcome.", *broken)}
    world.pages |= dict.fromkeys(broken, httpx.Response(500))
    outside.requests.clear()
    assert f"Stopped, because {MAX_FAILURES_IN_A_ROW} pages in a row" in sync(linked)
    assert len(requested(outside)) == MAX_FAILURES_IN_A_ROW + 2


def test_connection_test_only_loads_the_first_page(linked: TestClient, outside: Outside) -> None:
    outside.requests.clear()
    response = linked.post("/sources/1", data=LINKS | {"action": "test"})
    assert "The first page leads to 1 other page." in response.text
    assert requested(outside) == ["/robots.txt", "/"]


@pytest.mark.parametrize("limit", ["", "0", "2001", "many", "-1"])
def test_limit_is_checked(builder: TestClient, world: World, limit: str) -> None:
    form = LINKS | {"page_limit": limit}
    response = builder.post("/knowledge/1/sources/new/links", data=form)
    assert response.status_code == 400
    assert "from 1 to 2,000" in response.text
