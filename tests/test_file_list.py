import html
import re
import time

import pytest
from fastapi.testclient import TestClient

from ragitup.db import Connection
from tests.conftest import join, upload


@pytest.fixture
def shelf(builder: TestClient, db: Connection) -> TestClient:
    """Two knowledge bases with files in every state. No worker takes them, as they have no job."""
    builder.post("/knowledge", data={"name": "Travel", "sharing": "private"})
    rows = [
        (1, "Leave policy.pdf", 300, "ready", False),
        (1, "leave form.docx", 100, "failed", False),
        (1, "50%_off.txt", 200, "ready", True),
        (2, "Hotels.xlsx", 400, "ready", False),
    ]
    db.cursor().executemany(
        "INSERT INTO document (knowledge_base_id, name, kind, size, status, outdated)"
        " VALUES (%s, %s, 'txt', %s, %s, %s)",
        rows,
    )
    return builder


def names(client: TestClient, url: str) -> list[str]:
    response = client.get(url)
    assert response.status_code == 200, response.text
    return [
        html.unescape(name)
        for name in re.findall(r'<h3><a href="/documents/\d+">(.*?)</a>', response.text)
    ]


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("", ["50%_off.txt", "leave form.docx", "Leave policy.pdf"]),
        ("?q=LEAVE", ["leave form.docx", "Leave policy.pdf"]),
        ("?q=%25_", ["50%_off.txt"]),
        ("?q=new", []),
        ("?status=ready", ["Leave policy.pdf"]),
        ("?status=failed", ["leave form.docx"]),
        ("?status=outdated", ["50%_off.txt"]),
        ("?status=working", []),
        ("?q=policy&status=failed", []),
        ("?sort=old", ["Leave policy.pdf", "leave form.docx", "50%_off.txt"]),
        ("?sort=name", ["50%_off.txt", "leave form.docx", "Leave policy.pdf"]),
        ("?sort=large", ["Leave policy.pdf", "50%_off.txt", "leave form.docx"]),
        ("?status=off", []),
        # Changed by hand.
        ("?status=x&sort=;drop&base=2", ["50%_off.txt", "leave form.docx", "Leave policy.pdf"]),
    ],
)
def test_files_are_found_and_sorted(shelf: TestClient, query: str, found: list[str]) -> None:
    assert names(shelf, f"/knowledge/1{query}") == found


def test_all_files_are_on_one_page(shelf: TestClient) -> None:
    everything = ["50%_off.txt", "Hotels.xlsx", "leave form.docx", "Leave policy.pdf"]
    assert names(shelf, "/files?sort=name") == everything
    assert names(shelf, "/files?base=2") == ["Hotels.xlsx"]
    assert names(shelf, "/files?q=l&status=ready&sort=name") == ["Hotels.xlsx", "Leave policy.pdf"]
    assert "Travel" in shelf.get("/files").text


def test_all_files_leaves_out_private_ones_of_others(shelf: TestClient) -> None:
    other = join(shelf, "ben")
    assert names(other, "/files") == []
    assert names(other, "/files?base=2") == []
    page = other.get("/files?base=2").text
    assert "Travel" not in page
    assert "Handbook" not in page


def test_choices_stay_on_the_next_page_and_while_files_are_read(
    shelf: TestClient, db: Connection
) -> None:
    db.execute(
        "INSERT INTO document (knowledge_base_id, name, kind, size, status)"
        " SELECT 1, 'new=' || n, 'txt', 1, 'processing' FROM generate_series(1, 101) AS n"
    )
    page = html.unescape(shelf.get("/knowledge/1?q=new%3D&sort=old").text)
    assert "101 files found" in page
    [following] = re.findall(r'<a href="(.*?)">Next</a>', page)
    assert names(shelf, following) == ["new=101"]
    [refresh] = re.findall(r'hx-get="(.*?)"', page)
    assert names(shelf, refresh)[0] == "new=1"
    [refresh] = re.findall(r'hx-get="(.*?)"', html.unescape(shelf.get("/files?q=new").text))
    assert names(shelf, refresh)[0] == "new=101"


def test_nothing_found_can_be_undone(shelf: TestClient) -> None:
    page = shelf.get("/knowledge/1?q=nothing").text
    assert "0 files found" in page
    assert 'value="nothing"' in page
    assert "No files yet" not in page


def test_uploading_shows_all_files_again(builder: TestClient) -> None:
    assert "Ready" in upload(builder, "a.txt", b"Text")
    assert names(builder, "/files") == ["a.txt"]


def test_a_thousand_files_are_listed_in_time(builder: TestClient, db: Connection) -> None:
    db.execute(
        "INSERT INTO document (knowledge_base_id, name, kind, size, status)"
        " SELECT 1, 'File ' || n, 'txt', n, 'ready' FROM generate_series(1, 1000) AS n"
    )
    db.execute(
        "INSERT INTO chunk (document_id, position, point_id, text)"
        " SELECT id, n, gen_random_uuid(), 'Some text' FROM document, generate_series(1, 20) AS n"
    )
    start = time.perf_counter()
    assert len(names(builder, "/knowledge/1?q=file&sort=name&page=5")) == 100
    assert time.perf_counter() - start < 1
