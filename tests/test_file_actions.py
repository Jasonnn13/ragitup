import re
import urllib.parse
from dataclasses import replace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.db import Connection
from ragitup.retrieval.index import Index
from tests.conftest import (
    Outside,
    ask,
    join,
    passages,
    saved_files,
    storage,
    upload,
    wait_for_files,
)
from tests.test_file_list import names

RULES = b"Refunds are paid within 14 days."
OFFICE = b"The office opens at nine."


def switch(client: TestClient, document_id: int, action: str) -> None:
    response = client.post(f"/documents/{document_id}/state", data={"action": action})
    assert response.headers["location"] == f"/documents/{document_id}"


def test_file_is_left_out_and_found_again_at_once(builder: TestClient, outside: Outside) -> None:
    upload(builder, "rules.txt", RULES)
    upload(builder, "office.txt", OFFICE)
    switch(builder, 1, "disable")
    outside.requests.clear()
    assert passages(ask(builder, "refunds paid", threshold="0")) == [OFFICE.decode()]
    assert "turned off" in builder.get("/documents/1").text
    assert "Turned off" in builder.get("/knowledge/1").text
    assert names(builder, "/knowledge/1?status=off") == ["rules.txt"]
    assert names(builder, "/knowledge/1?status=ready") == ["office.txt"]
    switch(builder, 1, "enable")
    assert RULES.decode() in passages(ask(builder, "refunds paid", threshold="0"))
    # Only the two questions were sent to the embedding model, so nothing was processed again.
    embedded = [item for item in outside.requests if item.url.path.endswith("/embeddings")]
    assert len(embedded) == 2


def test_files_that_are_off_leave_room_for_others(builder: TestClient) -> None:
    for number in range(4):
        upload(builder, f"old{number}.txt", RULES)
    upload(builder, "new.txt", b"Refunds are paid within 30 days after a complaint.")
    for number in range(1, 5):
        switch(builder, number, "disable")
    found = passages(ask(builder, "refunds paid within 14 days", candidates="1", top_n="1"))
    assert found == ["Refunds are paid within 30 days after a complaint."]


def test_file_stays_off_when_it_is_processed_again(builder: TestClient) -> None:
    upload(builder, "rules.txt", RULES)
    switch(builder, 1, "disable")
    builder.post("/documents/1/process")
    upload(builder, "office.txt", OFFICE)
    assert passages(ask(builder, "refunds paid", threshold="0")) == [OFFICE.decode()]


@pytest.mark.parametrize(
    ("name", "saved"),
    [
        ("Refund  rules", "Refund rules.txt"),
        ("Refund rules.TXT", "Refund rules.TXT"),
        ("rules.pdf", "rules.pdf.txt"),
    ],
)
def test_file_is_renamed(builder: TestClient, name: str, saved: str) -> None:
    upload(builder, "a.txt", RULES)
    assert builder.post("/documents/1/name", data={"name": name}).status_code == 303
    assert names(builder, "/knowledge/1") == [saved]
    assert saved in ask(builder, "refunds")


@pytest.mark.parametrize("name", [" ", ".txt", "x" * 252])
def test_bad_file_names_are_refused(builder: TestClient, name: str) -> None:
    upload(builder, "a.txt", RULES)
    response = builder.post("/documents/1/name", data={"name": name})
    assert response.status_code == 400
    assert "Enter a name" in response.text
    assert names(builder, "/knowledge/1") == ["a.txt"]


def test_name_from_a_source_stays(builder: TestClient, db: Connection) -> None:
    db.execute(
        "INSERT INTO source (knowledge_base_id, kind, name, address, scope, interval_hours,"
        " auto_process, remove_deleted)"
        " VALUES (1, 'sitemap', 'Site', 'https://example.org', '', 0, false, false)"
    )
    db.execute(
        "INSERT INTO document (knowledge_base_id, name, kind, size, status, source_id, external_id)"
        " VALUES (1, 'Page', 'txt', 1, 'ready', 1, 'x')"
    )
    assert "Rename" not in builder.get("/documents/1").text
    response = builder.post("/documents/1/name", data={"name": "Other"})
    assert response.status_code == 400
    assert "data source" in response.text


def test_download_gives_the_same_file(builder: TestClient) -> None:
    page = b"<script>alert(1)</script><p>Refunds"
    upload(builder, "Größe.html", page)
    response = builder.get("/documents/1/download")
    assert response.content == page
    # A browser must save it and never run it.
    assert response.headers["content-type"] == "application/octet-stream"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment")
    assert "Größe.html" in urllib.parse.unquote(disposition)


def test_download_of_a_missing_file_is_explained(builder: TestClient, config: Config) -> None:
    upload(builder, "a.txt", RULES)
    [key] = saved_files(config)
    storage().delete_object(Bucket="ragitup", Key=key)
    response = builder.get("/documents/1/download")
    assert response.status_code == 400
    assert "missing" in response.text


def test_private_files_of_others_cannot_be_used(builder: TestClient) -> None:
    form = {"name": "Secret", "sharing": "private"}
    base = builder.post("/knowledge", data=form).headers["location"]
    builder.post(f"{base}/files", files={"files": ("plan.txt", RULES)})
    page = builder.get(base).text
    [document] = re.findall(r"/documents/\d+(?=\")", page)
    other = join(builder, "ben")
    assert other.get(f"{document}/download").status_code == 404
    assert other.post(f"{document}/state", data={"action": "disable"}).status_code == 404
    assert other.post(f"{document}/name", data={"name": "Mine"}).status_code == 404


def choose(client: TestClient, action: str, *files: int, query: str = "") -> Any:
    data = {"action": action, "file": [str(file) for file in files]}
    return client.post(f"/knowledge/1/chosen{query}", data=data)


@pytest.fixture
def three(builder: TestClient) -> TestClient:
    for name in ("a.txt", "b.txt", "c.txt"):
        upload(builder, name, RULES)
    return builder


def test_several_files_are_turned_off_and_on(three: TestClient) -> None:
    response = choose(three, "disable", 1, 3, query="?page=1&sort=name&q=txt&other=1")
    assert response.headers["location"] == "/knowledge/1?page=1&q=txt&sort=name"
    assert names(three, "/knowledge/1?status=off") == ["c.txt", "a.txt"]
    choose(three, "enable", 1)
    assert names(three, "/knowledge/1?status=off") == ["c.txt"]


def test_several_files_are_processed_again(three: TestClient, outside: Outside) -> None:
    outside.requests.clear()
    assert choose(three, "process", 1, 2).status_code == 303
    wait_for_files(three)
    assert len(outside.requests) == 2


def test_several_files_are_deleted(three: TestClient, config: Config) -> None:
    assert choose(three, "delete", 1, 2).status_code == 303
    assert names(three, "/knowledge/1") == ["c.txt"]
    assert len(passages(ask(three, "refunds", threshold="0"))) == 1
    assert len(saved_files(config)) == 1


def test_only_files_of_the_knowledge_base_are_changed(three: TestClient) -> None:
    three.post("/knowledge", data={"name": "Travel"})
    three.post("/knowledge/2/files", files={"files": ("trip.txt", RULES)})
    wait_for_files(three, 2)
    assert choose(three, "delete", 3, 4).status_code == 303
    assert names(three, "/knowledge/2") == ["trip.txt"]
    response = choose(three, "delete", 4)
    assert response.status_code == 400
    assert "Choose at least one file" in response.text


def test_unknown_actions_are_refused(three: TestClient) -> None:
    assert choose(three, "other", 1).status_code == 400
    bad = {"action": "delete", "file": ["x", "9" * 40, "-1"]}
    assert three.post("/knowledge/1/chosen", data=bad).status_code == 400
    assert len(names(three, "/knowledge/1")) == 3


def test_nothing_is_deleted_without_the_search(
    three: TestClient, broken_index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert isinstance(three.app, FastAPI)
    tools = three.app.state.tools
    monkeypatch.setattr(three.app.state, "tools", replace(tools, index=broken_index))
    response = choose(three, "delete", 1)
    assert response.status_code == 400
    assert "Nothing was deleted" in response.text
    assert len(names(three, "/knowledge/1")) == 3
