"""What the scripts of the app do in a browser."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ragitup.db import Connection
from tests.browser import LOST, Reply, page_after
from tests.test_searching import look


def test_list_that_refreshes_itself_survives_errors(
    builder: TestClient, db: Connection, tmp_path: Path
) -> None:
    builder.post("/knowledge/1/files", files={"files": ("leave.txt", b"25 vacation days.")})
    db.execute("DELETE FROM job")
    db.execute("UPDATE document SET status = 'waiting'")
    page = builder.get("/knowledge/1").text
    db.execute("UPDATE document SET status = 'ready'")
    replies: list[Reply] = [(503, "Broken"), LOST, (200, builder.get("/knowledge/1/files").text)]
    asked = []

    def answer(method: str, path: str) -> Reply:
        if path == "/knowledge/1":
            return 200, page
        if path.startswith("/knowledge/1/files"):
            asked.append(path)
            return replies.pop(0)
        return 404, ""

    shown = page_after(answer, "/knowledge/1", tmp_path, seconds=60)
    assert len(asked) == 3
    assert "Broken" not in shown
    assert "<h1>Handbook</h1>" in shown
    assert '<span class="state good">Ready</span>' in shown


@pytest.mark.parametrize("reply", [(503, "Broken"), LOST])
def test_summary_that_fails_says_so(assistant: TestClient, tmp_path: Path, reply: Reply) -> None:
    page = look(assistant, "vacation days", 1, summary="on")
    assert 'hx-post="/search/summary"' in page

    def answer(method: str, path: str) -> Reply:
        return (200, page) if path == "/search" else reply

    shown = page_after(answer, "/search", tmp_path)
    assert "Writing the summary" not in shown
    assert "This could not be loaded. Search again to retry." in shown
    assert "Broken" not in shown
