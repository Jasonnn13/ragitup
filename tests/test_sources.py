import gzip
import json
import re
import socket
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.db import Connection, single
from ragitup.main import create_app
from ragitup.retrieval.index import Index
from ragitup.sources import store
from ragitup.sources.download import Downloader
from ragitup.sources.origin import MAX_FAILURES_IN_A_ROW, SourceError
from ragitup.sources.sitemap import Sitemap
from ragitup.sources.syncer import Syncer
from tests.conftest import (
    Outside,
    ask,
    openrouter,
    passages,
    saved_files,
    stored_data,
    wait_for_files,
)
from tests.test_parsing import pdf_with_text

SITE = "https://www.example.com"
SITEMAP = f"{SITE}/sitemap.xml"
SITE_IP = "93.184.215.14"
TOKEN = "ntn_a-valid-token"
WEBSITE = {
    "address": SITEMAP,
    "interval_hours": "24",
    "auto_process": "on",
    "remove_deleted": "on",
}
LINKS = WEBSITE | {"address": SITE, "page_limit": "50"}
NOTION = {"token": TOKEN, "interval_hours": "24", "auto_process": "on", "remove_deleted": "on"}
LONG_AGO = "2026-01-05T10:00:00.000Z"


def html(title: str, text: str) -> httpx.Response:
    page = f"<title>{title}</title><nav>Menu</nav><main><p>{text}</p></main>"
    return httpx.Response(200, html=page)


class World:
    """Stands in for a website and for Notion."""

    def __init__(self) -> None:
        self.pages: dict[str, httpx.Response] = {
            "/leave": html("Leave", "Everyone has 25 vacation days."),
            "/travel": html("Travel", "Trains are booked in second class."),
        }
        self.special: dict[str, httpx.Response] = {}
        self.notes: dict[str, dict[str, Any]] = {}
        self.unlisted: set[str] = set()
        # The blocks in a Notion page or block, and the content of files in Notion.
        self.blocks: dict[str, list[dict[str, Any]]] = {}
        self.files: dict[str, httpx.Response] = {}
        self.busy = 0
        self.before: Callable[[httpx.Request], None] = lambda request: None

    def note(self, page_id: str, title: str, text: str, edited: str = LONG_AGO) -> None:
        self.notes[page_id] = {
            "object": "page",
            "id": page_id,
            "url": f"https://app.notion.com/{page_id}",
            "in_trash": False,
            "last_edited_time": edited,
            "properties": {"Name": {"type": "title", "title": [{"plain_text": title}]}},
            "text": text,
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.before(request)
        if request.url.host == "openrouter.ai":
            return openrouter(request)
        if request.url.host == "api.notion.com":
            return self._notion(request)
        if request.headers["host"] == "files.example.org":
            assert "authorization" not in request.headers
            return self.files[request.url.path]
        # The connection goes to the checked address, and only the header has the name.
        assert request.url.host == SITE_IP, f"Unexpected request to {request.url}"
        assert request.headers["host"] == "www.example.com"
        assert request.extensions["sni_hostname"] == "www.example.com"
        path = request.url.path
        if path in self.special:
            return self.special[path]
        if path == "/sitemap.xml":
            return httpx.Response(200, text=sitemap(*self.pages))
        return self.pages.get(path, httpx.Response(404))

    def _notion(self, request: httpx.Request) -> httpx.Response:
        if self.busy:
            self.busy -= 1
            return httpx.Response(429, headers={"Retry-After": "0"})
        assert request.headers["notion-version"] == "2026-12-01"
        if request.headers["authorization"] != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"code": "unauthorized"})
        path = request.url.path
        if path == "/v1/search":
            listed = [note for note in self.notes.values() if note["id"] not in self.unlisted]
            start = int(json.loads(request.content).get("start_cursor", 0))
            # One result per answer, so every test also follows the pages of the list.
            cursor = str(start + 1) if start + 1 < len(listed) else None
            return httpx.Response(
                200, json={"results": listed[start : start + 1], "next_cursor": cursor}
            )
        if path.startswith("/v1/blocks/"):
            return self._blocks(path.split("/")[3], path.endswith("/children"))
        note = self.notes.get(path.split("/")[3])
        if note is None:
            return httpx.Response(404, json={"code": "object_not_found"})
        if path.endswith("/markdown"):
            answer = {"markdown": note["text"], "truncated": False, "unknown_block_ids": []}
            return httpx.Response(200, json=answer | note.get("more", {}))
        return httpx.Response(200, json=note)

    def _blocks(self, block_id: str, children: bool) -> httpx.Response:
        if children:
            blocks = self.blocks.get(block_id, [])
            return httpx.Response(200, json={"results": blocks, "next_cursor": None})
        for block in sum(self.blocks.values(), []):
            if block["id"] == block_id:
                return httpx.Response(200, json=block)
        return httpx.Response(404, json={"code": "object_not_found"})


def file_block(block_id: str, name: str, kind: str = "file") -> dict[str, Any]:
    address = {"url": f"https://files.example.org/{name}?signature=1"}
    details = {"type": "file", "file": address} | ({"name": name} if kind == "file" else {})
    return {"id": block_id, "type": kind, kind: details, "has_children": False}


def sitemap(*paths: str) -> str:
    urls = "".join(f"<url><loc>{SITE}{path}</loc></url>" for path in paths)
    return f'<?xml version="1.0"?><urlset>{urls}</urlset>'


def resolve_to(monkeypatch: pytest.MonkeyPatch, **names: list[str]) -> None:
    """Replace name lookups for the given hosts, written with _ for a dot."""
    known = {name.replace("_", "."): addresses for name, addresses in names.items()}
    real = socket.getaddrinfo

    def look_up(host: Any, *args: Any, **options: Any) -> Any:
        name = host.decode() if isinstance(host, bytes) else host
        if name in known:
            return [(0, 0, 0, "", (address, 0)) for address in known[name]]
        return real(host, *args, **options)

    monkeypatch.setattr(socket, "getaddrinfo", look_up)


@pytest.fixture
def world(outside: Outside, monkeypatch: pytest.MonkeyPatch) -> World:
    resolve_to(monkeypatch, www_example_com=[SITE_IP], files_example_org=[SITE_IP])
    world = World()
    outside.reply = world
    return world


@pytest.fixture
def site(builder: TestClient, world: World) -> TestClient:
    """An admin with a synced website, which is the source with the ID 1."""
    add(builder, "sitemap", WEBSITE)
    assert "2 added" in wait_for_sync(builder)
    wait_for_files(builder)
    return builder


@pytest.fixture
def notion(builder: TestClient, world: World) -> TestClient:
    """An admin with a synced Notion workspace, which is the source with the ID 1."""
    world.note("page-1", "Leave", "Everyone has <b>25</b> vacation days.")
    world.note("page-2", "Travel", "Trains are booked in second class.")
    add(builder, "notion", NOTION)
    assert "2 added" in wait_for_sync(builder)
    wait_for_files(builder)
    return builder


def add(client: TestClient, kind: str, form: dict[str, str]) -> None:
    response = client.post(f"/knowledge/1/sources/new/{kind}", data=form)
    assert response.status_code == 303, response.text
    assert response.headers["location"].startswith("/sources/")


def wait_for_sync(client: TestClient) -> str:
    """Wait until source 1 is idle, and return the details of its last sync."""
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        page = client.get("/sources/1/syncs").text
        if "hx-get" not in page:
            return str(page.split("<li>")[1])
        time.sleep(0.02)
    raise AssertionError(f"Still syncing: {page}")


def sync(client: TestClient) -> str:
    assert client.post("/sources/1/sync").status_code == 303
    result = wait_for_sync(client)
    wait_for_files(client)
    return result


def found(client: TestClient, question: str) -> str:
    page = ask(client, question, threshold="0")
    problem = re.search(r'role="alert">(.*?)<', page)
    assert problem is None, problem
    return " ".join(passages(page))


def embedded(outside: Outside) -> int:
    return sum(request.url.path.endswith("/embeddings") for request in outside.requests)


def test_website_changes_show_up_after_the_next_sync(site: TestClient, world: World) -> None:
    assert "25 vacation days" in found(site, "vacation days")
    assert "Menu" not in found(site, "menu")

    world.pages["/leave"] = html("Leave", "Everyone has 30 vacation days.")
    world.pages["/remote"] = html("Remote work", "Two days a week at home.")
    del world.pages["/travel"]
    result = sync(site)
    assert "1 added, 1 changed, 1 removed" in result
    everything = found(site, "vacation days, trains and working at home")
    assert "30 vacation days" in everything and "Two days a week" in everything
    assert "25 vacation days" not in everything and "second class" not in everything


def test_notion_changes_show_up_after_the_next_sync(notion: TestClient, world: World) -> None:
    assert "Everyone has 25 vacation days." in found(notion, "vacation days")

    world.note("page-1", "Leave", "Everyone has 30 vacation days.", "2026-02-01T10:00:00.000Z")
    world.note("page-3", "Remote work", "Two days a week at home.")
    world.notes["page-2"]["in_trash"] = True
    result = sync(notion)
    assert "1 added, 1 changed, 1 removed" in result
    everything = found(notion, "vacation days, trains and working at home")
    assert "30 vacation days" in everything and "Two days a week" in everything
    assert "25 vacation days" not in everything and "second class" not in everything


@pytest.mark.parametrize("source", ["site", "notion"])
def test_unchanged_pages_are_not_embedded_again(
    source: str, outside: Outside, request: pytest.FixtureRequest
) -> None:
    client: TestClient = request.getfixturevalue(source)
    before = embedded(outside)
    assert "Nothing changed" in sync(client)
    assert embedded(outside) == before


def test_notion_pages_are_read_again_only_if_they_may_have_changed(
    notion: TestClient, world: World, outside: Outside
) -> None:
    now = datetime.now(UTC).isoformat()
    world.note("page-2", "Travel", "Trains are booked in first class.", now)
    assert "1 changed" in sync(notion)
    # Notion gives this time in minutes, so a second change can keep the same time.
    world.note("page-2", "Travel", "Trains are booked in third class.", now)
    outside.requests.clear()
    assert "1 changed" in sync(notion)
    read = [r.url.path for r in outside.requests if r.url.path.endswith("/markdown")]
    assert read == ["/v1/pages/page-2/markdown"]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx.Response(500), "HTTP 500"),
        (httpx.Response(404), "There is no sitemap"),
        (httpx.Response(200, text="<html>Sorry</html>"), "is not a sitemap"),
        (httpx.Response(200, text="<urlset></urlset>"), "lists no pages"),
        (httpx.Response(302, headers={"Location": "http://10.0.0.1/"}), "a different website"),
        (httpx.Response(302, headers={"Location": "/sitemap.xml"}), "without end"),
        (httpx.Response(200, content=b"\x1f\x8bbroken"), "is damaged"),
    ],
)
def test_failed_sync_keeps_the_content_and_shows_the_reason(
    site: TestClient, world: World, answer: httpx.Response, reason: str
) -> None:
    world.special["/sitemap.xml"] = answer
    result = sync(site)
    assert "Failed" in result and "Nothing changed" in result and reason in result
    assert "Last sync failed" in site.get("/knowledge/1/sources").text
    assert "25 vacation days" in found(site, "vacation days")


def test_connection_loss_fails_the_sync(site: TestClient, world: World) -> None:
    def fail(request: httpx.Request) -> None:
        if request.url.host == SITE_IP:
            raise httpx.ConnectError("offline")

    world.before = fail
    assert "could not be reached" in sync(site)
    assert "25 vacation days" in found(site, "vacation days")


def test_website_whose_pages_all_disappear_is_treated_as_broken(
    site: TestClient, world: World
) -> None:
    world.special = {path: httpx.Response(404) for path in world.pages}
    assert "None of the listed pages exists" in sync(site)
    assert "25 vacation days" in found(site, "vacation days")


def test_page_that_cannot_be_read_keeps_its_text(site: TestClient, world: World) -> None:
    world.pages["/leave"] = httpx.Response(500)
    world.pages["/travel"] = html("Travel", "Trains are booked in first class.")
    result = sync(site)
    assert "Done" in result and "1 changed, 1 could not be read" in result
    assert f"{SITE}/leave: The website answered with an error (HTTP 500)." in result
    everything = found(site, "vacation days and trains")
    assert "25 vacation days" in everything and "first class" in everything


def test_sync_stops_when_many_pages_in_a_row_fail(site: TestClient, world: World) -> None:
    for number in range(MAX_FAILURES_IN_A_ROW + 5):
        world.pages[f"/broken-{number}"] = httpx.Response(500)
    result = sync(site)
    assert "Failed" in result and f"{MAX_FAILURES_IN_A_ROW} could not be read" in result


def test_page_missing_at_its_address_is_removed(site: TestClient, world: World) -> None:
    world.special["/travel"] = httpx.Response(410)
    assert "1 removed" in sync(site)
    assert "second class" not in found(site, "trains")


def test_deleted_pages_can_be_kept(site: TestClient, world: World) -> None:
    form = {name: value for name, value in WEBSITE.items() if name != "remove_deleted"}
    assert site.post("/sources/1", data=form).status_code == 303
    del world.pages["/travel"]
    assert "Nothing changed" in sync(site)
    assert "second class" in found(site, "trains")


def test_notion_page_missing_from_the_search_is_kept(notion: TestClient, world: World) -> None:
    world.unlisted.add("page-2")
    assert "Nothing changed" in sync(notion)
    assert "second class" in found(notion, "trains")


def test_notion_without_shared_pages_removes_nothing(notion: TestClient, world: World) -> None:
    world.notes.clear()
    assert "shares no pages" in sync(notion)
    assert "25 vacation days" in found(notion, "vacation days")


def test_notion_is_asked_again_when_it_is_busy(notion: TestClient, world: World) -> None:
    world.busy = 2
    assert "Done" in sync(notion)


def test_long_notion_page_is_read_in_parts(notion: TestClient, world: World) -> None:
    world.note("page-1", "Leave", "The first part.", "2026-02-01T10:00:00.000Z")
    world.notes["page-1"]["more"] = {
        "truncated": True,
        "unknown_block_ids": ["part-2", "not-allowed"],
    }
    world.note("part-2", "", "The second part.")
    world.unlisted.add("part-2")
    assert "1 changed" in sync(notion)
    assert "The second part." in found(notion, "second part")


@pytest.fixture
def notion_files(notion: TestClient, world: World) -> TestClient:
    """An admin with a Notion page that has a PDF, and a text file inside of a list."""
    world.blocks = {
        "page-1": [
            {"id": "list", "type": "toggle", "toggle": {}, "has_children": True},
            {"id": "inner", "type": "child_page", "child_page": {}, "has_children": True},
            file_block("block-1", "rules.pdf", "pdf"),
            file_block("block-2", "archive.zip"),
        ],
        "list": [file_block("block-3", "Canteen.txt")],
        "inner": [file_block("block-4", "of another page.txt")],
    }
    world.files = {
        "/rules.pdf": httpx.Response(200, content=pdf_with_text("Refunds take 14 days")),
        "/Canteen.txt": httpx.Response(200, text="Lunch starts at noon."),
    }
    text = 'See <pdf source="x">the rules</pdf>.'
    world.note("page-1", "Leave", text, "2026-02-01T10:00:00.000Z")
    assert "2 added, 1 changed" in sync(notion)
    return notion


def test_files_on_notion_pages(notion_files: TestClient, world: World, outside: Outside) -> None:
    everything = found(notion_files, "refunds and lunch")
    assert "Refunds take 14 days" in everything and "Lunch starts at noon." in everything
    listed = notion_files.get("/knowledge/1").text
    assert "rules.pdf" in listed and "Canteen.txt" in listed and "archive.zip" not in listed

    assert "Nothing changed" in sync(notion_files)
    outside.requests.clear()
    assert "Nothing changed" in sync(notion_files)
    assert not [r for r in outside.requests if r.headers["host"] == "files.example.org"]

    world.files["/Canteen.txt"] = httpx.Response(200, text="Lunch starts at one.")
    world.blocks["page-1"].pop(2)
    world.note("page-1", "Leave", "The <file>plan</file>.", "2026-03-01T10:00:00.000Z")
    assert "2 changed, 1 removed" in sync(notion_files)
    everything = found(notion_files, "refunds and lunch")
    assert "starts at one" in everything and "14 days" not in everything

    del world.notes["page-1"]
    assert "2 removed" in sync(notion_files)


def test_new_file_that_cannot_be_loaded_is_tried_again(
    notion_files: TestClient, world: World
) -> None:
    world.blocks["page-1"].append(file_block("block-5", "Parking.txt"))
    world.note("page-1", "Leave", "The <file>plan</file>.", "2026-03-01T10:00:00.000Z")
    world.files["/Parking.txt"] = httpx.Response(500)
    assert "Parking.txt could not be loaded (HTTP 500)" in sync(notion_files)
    world.files["/Parking.txt"] = httpx.Response(200, text="Parking is free.")
    assert "1 added" in sync(notion_files)


def test_notion_file_in_the_private_network_is_refused(
    notion_files: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve_to(monkeypatch, files_example_org=["10.0.0.5"])
    world.note("page-1", "Leave", "The <file>plan</file>.", "2026-03-01T10:00:00.000Z")
    assert "not on the public internet" in sync(notion_files)


def test_files_count_as_pages(
    notion: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ragitup.sources.notion.MAX_PAGES", 3)
    world.blocks["page-1"] = [file_block(f"block-{n}", f"{n}.txt") for n in range(5)]
    world.files = {f"/{n}.txt": httpx.Response(200, text=f"File {n}.") for n in range(5)}
    world.note("page-1", "Leave", "<file>all</file>", "2026-02-01T10:00:00.000Z")
    result = sync(notion)
    assert "1 added, 1 changed" in result and "The rest was left out" in result


def test_pages_wait_when_automatic_processing_is_off(
    builder: TestClient, world: World, outside: Outside
) -> None:
    add(builder, "sitemap", {**WEBSITE, "auto_process": ""})
    wait_for_sync(builder)
    assert wait_for_files(builder).count("Not processed yet") == 2
    assert embedded(outside) == 0
    assert "2 new or changed pages are not processed" in builder.get("/sources/1").text

    builder.post("/sources/1/process")
    assert wait_for_files(builder).count("Ready") == 2
    world.pages["/leave"] = html("Leave", "Everyone has 30 vacation days.")
    assert "1 changed" in sync(builder)
    assert "Changed, not processed yet" in wait_for_files(builder)
    assert "25 vacation days" in found(builder, "vacation days")
    builder.post("/documents/1/process")
    wait_for_files(builder)
    assert "30 vacation days" in found(builder, "vacation days")


def test_document_links_to_the_original(site: TestClient) -> None:
    page = site.get("/documents/1").text
    assert f'href="{SITE}/leave"' in page and 'href="/sources/1"' in page


def test_deleting_a_source_deletes_its_pages(site: TestClient, config: Config) -> None:
    assert len(saved_files(config)) == 2
    assert site.post("/sources/1/delete").headers["location"] == "/knowledge/1/sources"
    assert "No files yet" in site.get("/knowledge/1").text
    assert found(site, "vacation days") == ""
    assert not saved_files(config)
    assert site.get("/sources/1").status_code == 404


def test_nothing_is_deleted_while_the_index_is_down(
    config: Config, outside: Outside, world: World, broken_index: Index, site: TestClient
) -> None:
    site.app.state.syncer.stop()  # type: ignore[attr-defined]
    site.app.state.worker.stop()  # type: ignore[attr-defined]
    app = create_app(config, httpx.MockTransport(outside), broken_index)
    with TestClient(app, follow_redirects=False) as client:
        client.cookies = site.cookies
        response = client.post("/sources/1/delete")
        assert response.status_code == 400 and "Nothing was deleted" in response.text
        del world.pages["/travel"]
        client.post("/sources/1/sync")
        assert "(Qdrant) is not responding" in wait_for_sync(client)
        assert client.get("/sources/1/syncs").text.count("2 pages in") == 1


def test_source_can_be_deleted_during_a_sync(
    site: TestClient,
    world: World,
    config: Config,
    db: Connection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def delete(request: httpx.Request) -> None:
        if request.url.path == "/travel":
            assert site.post("/sources/1/delete").status_code == 303

    site.app.state.syncer.stop()  # type: ignore[attr-defined]
    world.pages["/travel"] = html("Travel", "Trains are booked in first class.")
    world.pages["/new"] = html("New", "A new page.")
    world.before = delete
    store.request_sync(db, 1, 1000)
    syncer = Syncer(site.app.state.database, site.app.state.tools)  # type: ignore[attr-defined]
    assert syncer.run_next(db)
    assert "No files yet" in site.get("/knowledge/1").text
    assert not saved_files(config)
    assert "could not be synced" not in caplog.text


def test_sync_is_repeated_on_schedule(site: TestClient, db: Connection) -> None:
    due = single(db, "SELECT next_sync_at FROM source")["next_sync_at"]
    assert due == pytest.approx(time.time() + 24 * 3600, abs=60)
    assert store.start_next(db, due - 1) is None
    assert store.start_next(db, due) is not None
    assert store.start_next(db, due) is None

    site.post("/sources/1", data={**WEBSITE, "interval_hours": "0"})
    assert single(db, "SELECT next_sync_at FROM source")["next_sync_at"] is None


def test_request_during_a_sync_starts_another(site: TestClient, db: Connection) -> None:
    site.app.state.syncer.stop()  # type: ignore[attr-defined]
    store.request_sync(db, 1, 1000)
    assert store.start_next(db, 1000)
    store.request_sync(db, 1, 1001)
    assert store.start_next(db, 1002)


def test_only_recent_syncs_are_kept(site: TestClient, db: Connection) -> None:
    site.app.state.syncer.stop()  # type: ignore[attr-defined]
    for now in range(store.KEPT_RUNS + 5):
        store.request_sync(db, 1, now)
        started = store.start_next(db, now)
        assert started
        store.finish(db, started[1], "done", store.Changes(), "")
    assert len(store.list_runs(db, 1, 1000)) == store.KEPT_RUNS


def test_sync_interrupted_by_a_restart_runs_again(
    site: TestClient,
    world: World,
    config: Config,
    db: Connection,
    outside: Outside,
    index: Index,
) -> None:
    site.app.state.syncer.stop()  # type: ignore[attr-defined]
    site.app.state.worker.stop()  # type: ignore[attr-defined]
    store.request_sync(db, 1, 1000)
    store.start_next(db, 1000)
    world.pages["/remote"] = html("Remote work", "Two days a week at home.")
    app = create_app(config, httpx.MockTransport(outside), index)
    with TestClient(app, follow_redirects=False) as client:
        client.cookies = site.cookies
        assert "1 added" in wait_for_sync(client)
        assert "This sync was interrupted" in client.get("/sources/1").text


def test_sync_that_lost_the_database_runs_again(site: TestClient, db: Connection) -> None:
    """The end of such a sync cannot be saved, so it would seem to be running forever."""
    site.app.state.syncer.stop()  # type: ignore[attr-defined]
    store.request_sync(db, 1, 1000)
    assert store.start_next(db, 1000)
    syncer = Syncer(site.app.state.database, site.app.state.tools)  # type: ignore[attr-defined]
    assert syncer.run_next(db)
    assert "running" not in [run["status"] for run in store.list_runs(db, 1, 10)]


def test_app_stops_while_a_server_asks_to_wait(site: TestClient, world: World) -> None:
    world.special["/sitemap.xml"] = httpx.Response(503, headers={"Retry-After": "60"})
    site.post("/sources/1/sync")
    started = time.monotonic()
    site.app.state.syncer.stop()  # type: ignore[attr-defined]
    assert time.monotonic() - started < 3


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"address": ""}, "Enter the full address"),
        ({"address": "www.example.com/sitemap.xml"}, "Enter the full address"),
        ({"address": "file:///etc/passwd"}, "Enter the full address"),
        ({"address": "https://user:secret@example.com/"}, "Enter the full address"),
        ({"address": "http://[broken"}, "Enter the full address"),
        ({"scope": "https://other.example.org/"}, "must be on the same website"),
        ({"scope": f"{SITE}/missing"}, "lists no pages that begin with"),
        ({"interval_hours": "5"}, "Choose how often"),
        ({"address": f"{SITE}/leave"}, "is not a sitemap"),
    ],
)
def test_website_that_does_not_work_is_not_added(
    builder: TestClient, world: World, change: dict[str, str], message: str
) -> None:
    response = builder.post("/knowledge/1/sources/new/sitemap", data=WEBSITE | change)
    assert response.status_code == 400
    assert message in response.text
    assert "/sources/1" not in builder.get("/knowledge/1/sources").text


@pytest.mark.parametrize(
    ("token", "message"),
    [("", "Enter the API token"), ("ntn_wrong", "did not accept the token"), ("ü", "Enter the")],
)
def test_notion_token_is_checked(
    builder: TestClient, world: World, token: str, message: str
) -> None:
    response = builder.post("/knowledge/1/sources/new/notion", data=NOTION | {"token": token})
    assert response.status_code == 400
    assert message in response.text


def test_saved_token_is_used_and_never_shown(notion: TestClient, config: Config) -> None:
    form = NOTION | {"token": "", "name": "Our wiki"}
    response = notion.post("/sources/1", data=form | {"action": "test"})
    assert "It works. Found 2 pages." in response.text
    assert notion.post("/sources/1", data=form).status_code == 303
    page = notion.get("/sources/1").text
    assert "Our wiki" in page and TOKEN not in page
    assert TOKEN.encode() not in stored_data(config)


def test_connection_test_does_not_wait_for_a_busy_server(notion: TestClient, world: World) -> None:
    world.busy = 1
    response = notion.post("/sources/1", data=NOTION | {"action": "test"})
    assert response.status_code == 400
    assert "The server is busy" in response.text


def test_only_the_chosen_part_of_a_website_is_read(site: TestClient, world: World) -> None:
    assert site.post("/sources/1", data=WEBSITE | {"scope": f"{SITE}/le"}).status_code == 303
    assert "1 removed" in wait_for_sync(site)


def test_sitemap_index_and_packed_sitemaps(builder: TestClient, world: World) -> None:
    packed = gzip.compress(sitemap("/leave").encode())
    world.special = {
        "/sitemap.xml": httpx.Response(
            200,
            text=f"<sitemapindex><sitemap><loc>{SITE}/a.xml.gz</loc></sitemap>"
            f"<sitemap><loc> <![CDATA[{SITE}/b.xml?x=1&y=2]]> </loc></sitemap>"
            "<sitemap><loc>http://169.254.169.254/c.xml</loc></sitemap></sitemapindex>",
        ),
        "/a.xml.gz": httpx.Response(200, content=packed),
        "/b.xml": httpx.Response(200, text=sitemap("/travel", "/leave#again")),
    }
    add(builder, "sitemap", WEBSITE)
    assert "2 added" in wait_for_sync(builder)


def test_sitemaps_after_the_page_limit_are_not_read(
    builder: TestClient, world: World, outside: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ragitup.sources.sitemap.MAX_PAGES", 1)
    children = "".join(f"<loc>{SITE}/{name}.xml</loc>" for name in "abc")
    index = httpx.Response(200, text=f"<sitemapindex>{children}</sitemapindex>")
    listed = httpx.Response(200, text=sitemap(*world.pages))
    world.special = {"/sitemap.xml": index, "/a.xml": listed}
    add(builder, "sitemap", WEBSITE)
    assert "The rest was left out" in wait_for_sync(builder)
    assert "/b.xml" not in {request.url.path for request in outside.requests}


def test_pages_of_other_websites_are_never_requested(
    builder: TestClient, world: World, outside: Outside
) -> None:
    urls = ["http://127.0.0.1:6333/collections", "https://example.com:8443/x", f"{SITE}/leave"]
    text = "".join(f"<loc>{url}</loc>" for url in urls)
    world.special["/sitemap.xml"] = httpx.Response(200, text=f"<urlset>{text}</urlset>")
    world.special["/leave"] = httpx.Response(302, headers={"Location": "http://127.0.0.1:6333/"})
    add(builder, "sitemap", WEBSITE)
    assert "a different website" in wait_for_sync(builder)
    assert {r.url.host for r in outside.requests} == {"openrouter.ai", SITE_IP}


def test_too_many_or_too_large_pages(
    site: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ragitup.sources.sitemap.MAX_PAGES", 1)
    result = sync(site)
    # The pages after the limit still exist, so they are not removed.
    assert "The rest was left out" in result and "removed" not in result

    monkeypatch.setattr("ragitup.sources.sitemap.MAX_PAGES", 2000)
    monkeypatch.setattr("ragitup.sources.website.MAX_PAGE_BYTES", 1024**2)
    world.pages["/leave"] = html("Leave", "x" * 1024**2)
    assert "It is larger than 1 MB." in sync(site)


def test_forms_explain_the_kind_of_source(builder: TestClient) -> None:
    kinds = builder.get("/knowledge/1/sources").text
    assert "The newest emails of one folder" in kinds
    assert "/knowledge/1/sources/new/email" in kinds
    assert "sitemap" in builder.get("/knowledge/1/sources/new/sitemap").text
    assert re.search("API token", builder.get("/knowledge/1/sources/new/notion").text)
    assert builder.get("/knowledge/1/sources/new/other").status_code == 404


def no_wait(seconds: float) -> None:
    raise AssertionError("Not expected to wait")


@pytest.mark.parametrize(
    "addresses",
    [
        ["127.0.0.1"],
        ["10.0.0.5"],
        ["169.254.169.254"],
        ["100.64.0.1"],
        ["0.0.0.0"],  # noqa: S104
        ["224.0.0.1"],
        ["::1"],
        ["fd00::1"],
        ["::ffff:127.0.0.1"],
        ["64:ff9b::7f00:1"],
        ["2002:7f00:1::"],
        [SITE_IP, "10.0.0.5"],
    ],
)
def test_private_addresses_are_refused_unless_allowed(
    addresses: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve_to(monkeypatch, wiki_example_com=addresses)
    requests: list[httpx.Request] = []

    def reply(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text="<urlset><loc>https://wiki.example.com/a</loc></urlset>")

    downloader = Downloader(httpx.Client(transport=httpx.MockTransport(reply)), no_wait)
    address = "https://wiki.example.com/sitemap.xml"
    with pytest.raises(SourceError, match="not on the public internet"):
        Sitemap(downloader, address, "", ()).list_pages()
    assert not requests
    assert Sitemap(downloader, address, "", ("wiki.example.com",)).list_pages().pages


def test_www_name_of_a_public_website_cannot_lead_into_the_private_network(
    builder: TestClient, world: World, outside: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve_to(monkeypatch, www_example_com=[SITE_IP], example_com=["10.0.0.5"])
    listed = "<urlset><loc>https://example.com/secret</loc></urlset>"
    world.special["/sitemap.xml"] = httpx.Response(200, text=listed)
    add(builder, "sitemap", WEBSITE)
    assert "not on the public internet" in wait_for_sync(builder)
    assert {r.url.host for r in outside.requests} == {"openrouter.ai", SITE_IP}


def test_unknown_host_is_explained(builder: TestClient) -> None:
    form = WEBSITE | {"address": "https://does-not-exist.invalid/sitemap.xml"}
    response = builder.post("/knowledge/1/sources/new/sitemap", data=form)
    assert "could not be reached" in response.text


def test_page_packed_several_times_is_not_unpacked(site: TestClient, world: World) -> None:
    packed = gzip.compress(gzip.compress(b"<main>Text</main>"))
    headers = {"Content-Type": "text/html", "Content-Encoding": "gzip, gzip"}
    world.pages["/leave"] = httpx.Response(200, content=packed, headers=headers)
    assert "packed in an unusual way" in sync(site)
