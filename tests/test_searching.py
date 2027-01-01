import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.conftest import LEAVE, Outside, join, passages, upload
from tests.test_assistants import says
from tests.test_sharing import share_base

SETTINGS = {"threshold": "20", "keyword_weight": "30", "candidates": "64", "top_n": "8"}


def look(client: TestClient, question: str, *bases: int, **fields: str) -> str:
    form = SETTINGS | fields | {"question": question, "knowledge": [str(base) for base in bases]}
    page: str = client.post("/search", data=form).text
    return page


@pytest.fixture
def library(builder: TestClient) -> TestClient:
    """Has a passage about vacation days in each of two knowledge bases."""
    builder.post("/knowledge", data={"name": "Travel"})
    text = b"Vacation days can be spent on trips."
    builder.post("/knowledge/2/files", files={"files": ("trips.txt", text)})
    upload(builder, "leave.txt", LEAVE)
    return builder


def test_several_knowledge_bases(library: TestClient) -> None:
    page = library.get("/search").text
    assert page.count('name="knowledge"') == 2
    assert page.count("checked") >= 2
    assert len(passages(look(library, "vacation days", 1, 2))) == 2
    page = look(library, "vacation days", 2)
    assert passages(page) == ["Vacation days can be spent on trips."]
    assert "/search/summary" not in page
    assert "/search/related" not in page


def test_private_knowledge_of_others(library: TestClient, outside: Outside) -> None:
    ben = join(library, "Ben")
    assert "nothing to search yet" in ben.get("/search").text
    assert "Choose at least one" in look(ben, "vacation days", 1, 2)
    share_base(library, "public")
    assert passages(look(ben, "vacation days", 1, 2)) == [LEAVE.decode()]
    outside.requests.clear()
    form = {"question": "vacation days", "passage": ["1", "2"]}
    ben.post("/search/summary", data=form)
    sent = b"".join(request.content for request in outside.requests)
    assert LEAVE in sent
    assert b"trips" not in sent


def test_summary_cites_the_passages(library: TestClient, outside: Outside) -> None:
    page = look(library, "vacation days", 1, 2, summary="on")
    assert 'hx-post="/search/summary"' in page
    ids = re.findall(r'name="passage" value="(\d+)"', page)
    assert len(ids) == 2
    outside.reply = says("Days are for trips [2]. Wrong [7].")
    form = {"question": "vacation days", "passage": ids}
    page = library.post("/search/summary", data=form).text
    assert 'href="#result-2"' in page
    assert "7" not in page
    system = json.loads(outside.requests[-1].content)["messages"][0]["content"]
    first = passages(look(library, "vacation days", 1, 2))[0]
    assert re.search(r"\[1\] From “\w+.txt”:\n" + re.escape(first), system)
    outside.reply = says("NO_ANSWER.")
    assert "do not answer this" in library.post("/search/summary", data=form).text


def test_passage_number_that_cannot_exist(library: TestClient) -> None:
    form = {"question": "vacation days", "passage": ["9" * 25]}
    assert library.post("/search/summary", data=form).status_code == 200


def test_related_searches(library: TestClient, outside: Outside) -> None:
    assert 'hx-post="/search/related"' in look(library, "vacation days", 1, related="on")
    outside.reply = says('1. Sick leave\n- "Trips <abroad>"\n\nvacation days\n', "x" * 300)
    page = library.post("/search/related", data={"question": "vacation days"}).text
    assert re.findall(r'value="([^"]+)"', page) == ["Sick leave", "Trips &lt;abroad&gt;"]
    # A click searches for the suggestion and not for the text in the field.
    assert 'value="trips"' in look(library, "vacation days", 1, again="trips")


def test_problems_are_explained(library: TestClient, outside: Outside) -> None:
    assert "Lowest score must be" in look(library, "vacation days", 1, threshold="200")
    assert "Enter a question" in look(library, " ", 1)
    assert "Choose at least one" in look(library, "vacation days")
    outside.reply = lambda request: httpx.Response(503)
    for path in ("summary", "related"):
        form = {"question": "vacation days", "passage": ["1"]}
        response = library.post(f"/search/{path}", data=form)
        assert response.status_code == 200
        assert "HTTP 503" in response.text
