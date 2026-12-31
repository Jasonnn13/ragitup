"""A column of a table can be a label, with a value for each row."""

import html
import re
import time
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ragitup.db import Connection
from ragitup.knowledge.chunking import Rules
from ragitup.knowledge.columns import column_names, split_table
from ragitup.knowledge.parsing import Block
from tests.conftest import Outside, passages, upload, wait_for_files
from tests.conftest import ask as try_search
from tests.test_api import Program, new_key
from tests.test_assistants import change, chat, chat_requests
from tests.test_explaining import explain, failed_step, why
from tests.test_file_filter import (
    QUESTION,
    by_api,
    by_chat_app,
    by_test_chat,
    by_test_question,
    by_thorough_answer,
    by_thorough_api,
    by_thorough_chat_app,
    by_web_chat,
    only,
)
from tests.test_knowledge import SETTINGS
from tests.test_labels import add, give
from tests.test_searching import look
from tests.test_testing import Model

ROOMS = """City,Room,Price,Free from
Bonn,Harbour,80,2026-01-31
Oslo,Garden,"1,250.50",2027-06-01
Rome,Tower,on request
"""
CHEAP = only(("Price", "<=", "100"))


@pytest.fixture
def rooms(assistant: TestClient) -> TestClient:
    """The assistant with ID 1, and the files leave.txt (1) and rooms.csv (2).

    Price (1) and Free (2) are labels from a column that is also searched. Town (3) is not.
    """
    assistant.post("/knowledge/1/settings", data={**SETTINGS, "parser": "table"})
    add(assistant, name="Price", kind="number", from_column="price", searched="on")
    add(assistant, name="Free", kind="date", from_column=" Free  from ", searched="on")
    add(assistant, name="Town", kind="text", from_column="City")
    upload(assistant, "rooms.csv", ROOMS.encode())
    return assistant


def found(page: str) -> set[str]:
    """Return the rooms that a search found, or the start of other passages."""
    return {
        room[1] if (room := re.search(r"Room: (\w+)", text)) else text[:14]
        for text in passages(page)
    }


def row(*cells: str, table: int = 1) -> Block:
    return Block("\t".join(cells) + "\n", table=table)


@pytest.mark.parametrize(
    ("fields", "names"),
    [
        (CHEAP, {"Harbour"}),
        (only(("price", ">=", "1250.5")), {"Garden"}),
        (only(("Price", ">=", "0")), {"Harbour", "Garden"}),
        (only(("Price", "!=", "80")), {"Garden"}),
        # A cell that is not a number has no value, and neither does another file.
        (only(("Price", "<=", "100"), missing=True), {"Harbour", "Tower", "Every employee"}),
        (only(("Free", ">=", "2027-01-01")), {"Garden"}),
        (only(("Town", "=", "rome")), {"Tower"}),
        (only(("Town", "=", "Rome"), ("Town", "=", "Bonn")), {"Tower", "Harbour"}),
        (only(("Town", "!=", "Rome"), ("Price", ">=", "100")), {"Garden"}),
        (only(("Town", "=", "Paris")), set()),
        (only(("", "=", "")), {"Harbour", "Garden", "Tower", "Every employee"}),
    ],
)
def test_conditions_for_rows(rooms: TestClient, fields: dict[str, Any], names: set[str]) -> None:
    assert found(try_search(rooms, "Which room?", threshold="0", **fields)) == names


def test_column_that_is_not_searched_is_in_no_passage(rooms: TestClient, db: Connection) -> None:
    page = html.unescape(rooms.get("/documents/2").text)
    assert "Room: Harbour\nPrice: 80\nFree from: 2026-01-31</p>" in page
    assert "City: " not in page
    assert "<span>Town: Bonn</span>" in page
    assert "“Price” (1)" in rooms.get("/knowledge/1").text
    texts = " ".join(item["text"] for item in db.execute("SELECT text FROM chunk"))
    assert "Bonn" not in texts


@pytest.mark.parametrize(
    "asks",
    [
        by_test_chat,
        by_web_chat,
        by_thorough_answer,
        by_api,
        by_thorough_api,
        by_chat_app,
        by_thorough_chat_app,
        by_test_question,
    ],
)
def test_no_way_of_asking_leaves_the_filter(
    rooms: TestClient, outside: Outside, asks: Callable[..., None]
) -> None:
    outside.reply = Model()
    assert change(rooms, allow_thorough="on", threshold="0", **CHEAP).status_code == 303
    asks(rooms)
    sent = str(chat_requests(outside))
    assert "Harbour" in sent
    assert "Garden" not in sent
    change(rooms, allow_thorough="on", threshold="0")
    asks(rooms)
    assert "Garden" in str(chat_requests(outside))


def test_search_page_and_api_find_only_matching_rows(rooms: TestClient) -> None:
    assert found(look(rooms, "Which room?", 1, threshold="0", **CHEAP)) == {"Harbour"}
    reader = Program(rooms, new_key(rooms, "/knowledge/1"))
    body = {"question": "Which room?", "threshold": 0, "filter": ["Town = Oslo"]}
    [passage] = reader.post("/search", json=body).json()["passages"]
    assert "Garden" in passage["text"]


def test_row_goes_before_its_file(rooms: TestClient) -> None:
    for document in (1, 2):
        give(rooms, document, _1="50", _3="Rome")
    # The price of the tower cannot be read, so it does not get the one of its file.
    assert found(try_search(rooms, "Which room?", threshold="0", **CHEAP)) == {
        "Harbour",
        "Every employee",
    }
    # Without the column, the label of the whole file counts for each row again.
    label = {"name": "Town", "kind": "text", "from_column": ""}
    assert rooms.post("/labels/3", data=label).status_code == 303
    page = try_search(rooms, "Which room?", threshold="0", **only(("Town", "=", "Rome")))
    assert found(page) == {"Harbour", "Garden", "Tower", "Every employee"}


def test_small_parts_of_other_rows_are_not_found(rooms: TestClient) -> None:
    rooms.post("/knowledge/1/settings", data={**SETTINGS, "parser": "table", "part_size": "20"})
    long = ROOMS + "Lima," + "Quiet room with a view of the sea. " * 20 + ",900,\n"
    upload(rooms, "more.csv", long.encode())
    fields = only(("Town", "=", "Oslo"))
    texts = passages(try_search(rooms, "A view of the sea?", threshold="0", **fields))
    assert len(texts) == 2
    assert all("Garden" in text for text in texts)


def test_changed_value_of_a_row_counts_at_once(rooms: TestClient, db: Connection) -> None:
    [chunk] = db.execute("SELECT id FROM chunk WHERE text LIKE '%%Tower%%'").fetchall()
    url = f"/passages/{chunk['id']}"
    form = {"action": "save", "text": "Room: Tower\nPrice: 95", "label-1": "95", "label-3": "Rome"}
    refused = rooms.post(url, data={**form, "label-1": "cheap"})
    assert refused.status_code == 400
    assert "Price: enter a number" in refused.text
    assert 'name="label-1" value="cheap"' in refused.text
    assert rooms.post(url, data=form).status_code == 303
    page = try_search(rooms, "Which room?", threshold="0", **CHEAP)
    assert found(page) == {"Harbour", "Tower"}


def test_columns_are_offered_as_labels(rooms: TestClient) -> None:
    page = html.unescape(rooms.get("/knowledge/1/labels").text)
    assert re.findall(r"<h3>(.*?)</h3>\s*<p class=\"soft\">(.*?)</p>\s*</div>", page) == [
        ("City", "Not searched, only the label “Town”"),
        ("Free from", "Searched, and the label “Free”"),
        ("Price", "Searched, and the label “Price”"),
        ("Room", "Searched"),
    ]
    assert "From the column “City”, which is not searched. 3 rows have it" in page
    assert "From the column “price”. 2 rows have it" in page
    assert re.findall(r"\?column=(.*?)#", page) == ["Room"]
    page = rooms.get("/knowledge/1/labels?column=Room").text
    assert re.search(r'name="name" value="Room"', page)
    assert re.search(r'name="from_column" value="Room"', page)


def test_labels_without_tables_do_not_mention_columns(assistant: TestClient) -> None:
    assert "column" not in assistant.get("/knowledge/1/labels").text


def test_filter_is_the_reason_for_a_bad_answer(rooms: TestClient) -> None:
    change(rooms, threshold="0", **CHEAP)
    link = why(rooms, chat(rooms, QUESTION)[-1])
    page = explain(rooms, link, "The garden room")
    assert failed_step(page) == 1
    assert "The assistant used only table rows where “Price is at most 100”." in page
    assert "This row of “rooms.csv” has “1250.5” there." in page
    assert "Check “Price” of this row." in page
    assert "has no value there" in explain(rooms, link, "The tower room")
    change(rooms, threshold="0")
    assert "The settings have changed since this answer." in explain(rooms, link, "The garden room")


def test_table_from_before_stays_as_it_was(rooms: TestClient, db: Connection) -> None:
    """A table that was processed before the update has no columns and no values."""
    db.execute("UPDATE document SET columns = ''")
    db.execute("UPDATE chunk SET labels = '{}'")
    give(rooms, 2, _3="Many")
    everything = {"Harbour", "Garden", "Tower"}
    page = try_search(rooms, "Which room?", threshold="0", **only(("Town", "=", "Many")))
    assert found(page) == everything
    assert "Which room" in try_search(rooms, "Which room?", threshold="0")


def test_file_without_a_searched_column_is_refused(rooms: TestClient) -> None:
    assert "No column with text is searched." in upload(rooms, "c.csv", b"City\nBonn\nOslo\n")
    page = upload(rooms, "d.csv", b"City,Room\nBonn,Attic\nOslo,\n")
    assert "1 row has no text in a searched column" in page


@pytest.mark.parametrize(
    ("kind", "cell", "value"),
    [
        ("number", "1,200", "1200"),
        ("number", "$1,234,567.50", "1234567.5"),
        ("number", "-€ 12", "-12"),
        ("number", "12.5%", "12.5"),
        ("number", "0.333333333333333", "0.333333"),
        ("number", "3,5", ""),
        ("number", "1.2.3", ""),
        ("date", "2026-12-31 14:30:00", "2026-12-31"),
        ("date", "31/12/2026", ""),
        ("text", "  Ada\0  L. ", "Ada L."),
        ("text", "x" * 201, ""),
        ("choice", "hr", "HR"),
        ("choice", "Sales", ""),
    ],
)
def test_cells_become_values(kind: str, cell: str, value: str) -> None:
    label = {
        "id": 7,
        "name": "Label",
        "kind": kind,
        "options": "HR\nIT",
        "from_column": "Cell",
        "searched": True,
    }
    split = split_table([row("Cell", "Name"), row(cell, "x")], Rules(50, 0, ["."]), [label])
    assert split is not None
    [(_, values)], note = split
    assert values == {7: value}
    assert (note is None) == bool(value)


def test_names_of_columns() -> None:
    blocks = [
        Block("Text\n"),
        row("City", "", "Price"),
        row("Bonn", "x", "1"),
        row("Alone", table=2),
        row(" city", "Code", table=3),
        row("Oslo", "O", table=3),
    ]
    assert column_names(blocks) == ["City", "Price", "Code"]


def test_a_thousand_rows_are_filtered_in_time(rooms: TestClient) -> None:
    lines = [f"Town {n % 50},Room{n},{n},2027-01-01" for n in range(1000)]
    upload(rooms, "big.csv", "\n".join(["City,Room,Price,Free from", *lines]).encode())
    wait_for_files(rooms)
    fields = only(("Town", "=", "Town 7"), ("Price", ">=", "500"))
    start = time.perf_counter()
    page = try_search(rooms, "Which room?", threshold="0", top_n="50", **fields)
    assert time.perf_counter() - start < 1
    assert found(page) == {f"Room{n}" for n in range(507, 1000, 50)}
