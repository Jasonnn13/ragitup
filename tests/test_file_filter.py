"""Files outside a filter must never be found, wherever a question comes from."""

import re
import time
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ragitup.db import Connection
from ragitup.publishing import store
from ragitup.publishing.service import RequestLimit, answer_in_chat_app
from tests.conftest import Outside, passages, upload
from tests.conftest import ask as try_search
from tests.test_api import Program, new_key
from tests.test_assistants import change, chat, chat_requests
from tests.test_explaining import explain, failed_step, why
from tests.test_labels import add, give
from tests.test_publishing import public_id
from tests.test_searching import look
from tests.test_testing import Model
from tests.test_testing import add as add_test
from tests.test_testing import run as run_tests

QUESTION = "How many vacation days?"
ALLOWED = "Every employee has 25 vacation days a year."
OTHER = "Every employee had 19 vacation days a year."
TODAY = date.today()


def only(*conditions: tuple[str, str, str], missing: bool = False) -> dict[str, Any]:
    """The fields of a form with these conditions."""
    labels, tests, values = zip(*conditions, strict=True)
    return {
        "filter_label": labels,
        "filter_test": tests,
        "filter_value": values,
        "filter_missing": "on" if missing else "",
    }


HR = only(("Department", "=", "HR"))


@pytest.fixture
def two(assistant: TestClient) -> TestClient:
    """The assistant with ID 1, and the files leave.txt (1, HR) and old.txt (2, Finance)."""
    upload(assistant, "old.txt", OTHER.encode())
    add(assistant, name="Department", kind="choice", options="HR\nFinance\nIT")
    add(assistant, name="Valid until", kind="date")
    add(assistant, name="Version", kind="number")
    add(assistant, name="Author", kind="text")
    give(assistant, 1, _1="HR", _2=TODAY.isoformat(), _3="10", _4="Mira Holm")
    give(assistant, 2, _1="Finance", _2=(TODAY - timedelta(days=1)).isoformat(), _3="9.5")
    return assistant


@pytest.mark.parametrize(
    ("fields", "found"),
    [
        (only(("Department", "=", "HR")), {ALLOWED}),
        (only(("department", "=", "hr")), {ALLOWED}),
        (only(("Department", "!=", "HR")), {OTHER}),
        (only(("Department", "=", "IT")), set()),
        # One of several values of the same label is enough, but every label counts.
        (only(("Department", "=", "HR"), ("Department", "=", "Finance")), {ALLOWED, OTHER}),
        (only(("Department", "!=", "HR"), ("Department", "!=", "Finance")), set()),
        (only(("Department", "=", "Finance"), ("Version", "=", "10")), set()),
        (only(("Valid until", ">=", "today")), {ALLOWED}),
        (only(("Valid until", "<=", "Today")), {ALLOWED, OTHER}),
        (only(("Valid until", "=", TODAY.isoformat())), {ALLOWED}),
        # As text, "9.5" would come after "10".
        (only(("Version", ">=", "9.6")), {ALLOWED}),
        (only(("Version", "<=", "9.50")), {OTHER}),
        # Only one file has an author.
        (only(("Author", "=", "mira holm")), {ALLOWED}),
        (only(("Author", "!=", "Jonas Beck")), {ALLOWED}),
        (only(("Author", "!=", "Mira Holm"), missing=True), {OTHER}),
        (only(("", "=", "")), {ALLOWED, OTHER}),
    ],
)
def test_conditions(two: TestClient, fields: dict[str, Any], found: set[str]) -> None:
    assert set(passages(try_search(two, QUESTION, **fields))) == found


@pytest.mark.parametrize(
    ("condition", "problem"),
    [
        (("Country", "=", "DE"), "No chosen knowledge base has the label “Country”."),
        (("Department", "=", "Sales"), "Department: choose one of the list."),
        (("Department", ">=", "HR"), "can only be compared with “is” and “is not”"),
        (("Department", "~", "HR"), "Choose how “Department” should be compared."),
        (("Department", "=", " "), "Enter the value that “Department” should be compared with."),
        (("", "=", "HR"), "Choose the label that should have the value “HR”."),
        (("Valid until", ">=", "soon"), "Valid until: enter a date"),
        (("Version", "<=", "today"), "Version: enter a number"),
    ],
)
def test_bad_conditions_are_refused(
    two: TestClient, condition: tuple[str, str, str], problem: str
) -> None:
    for page in (try_search(two, QUESTION, **only(condition)), change(two, **only(condition)).text):
        assert problem in page
    assert "Use at most 10 conditions" in change(two, **only(*[("Author", "=", "x")] * 11)).text


def by_test_chat(client: TestClient) -> None:
    chat(client, QUESTION)


def by_web_chat(client: TestClient) -> None:
    client.post("/assistants/1/publish/state", data={"action": "publish"})
    data = {"question": QUESTION, "filter_label": "", "filter_missing": "on"}
    assert client.post(f"/chat/{public_id(client)}", data=data).status_code == 200


def by_thorough_answer(client: TestClient) -> None:
    client.post("/assistants/1/chat", data={"question": QUESTION, "thorough": "1"})


def by_api(client: TestClient, thorough: bool = False) -> None:
    program = Program(client, new_key(client, "/assistants/1"))
    messages = [{"role": "user", "content": QUESTION}]
    more = {"filter": [], "filter_missing": True, "file_filter": ""}
    assert program.ask(messages, thorough=thorough, **more).status_code == 200


def by_thorough_api(client: TestClient) -> None:
    by_api(client, thorough=True)


def by_chat_app(client: TestClient, thorough: bool = False) -> None:
    """Ask like a bot for Discord or Telegram."""
    client.post("/assistants/1/publish/state", data={"action": "publish"})
    state: Any = client.app.state  # type: ignore[attr-defined]
    with state.database.connection() as db:
        store.save_bot(db, "discord", 1, b"unreadable")
        store.save_choices(db, "discord", 1, {"thorough": thorough})
    answer_in_chat_app(state.database, state.tools, RequestLimit(), "discord", 1, None, QUESTION)


def by_thorough_chat_app(client: TestClient) -> None:
    by_chat_app(client, thorough=True)


def by_test_question(client: TestClient) -> None:
    add_test(client, document_name="")
    run_tests(client)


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
    two: TestClient, outside: Outside, asks: Callable[..., None]
) -> None:
    outside.reply = Model()
    assert change(two, allow_thorough="on", **HR).status_code == 303
    asks(two)
    sent = str(chat_requests(outside))
    assert ALLOWED in sent
    assert OTHER not in sent
    # The same way finds the other file as soon as the assistant may use it.
    change(two, allow_thorough="on")
    asks(two)
    assert OTHER in str(chat_requests(outside))


def test_file_is_found_again_with_the_next_question(two: TestClient) -> None:
    change(two, **HR)
    assert "19 vacation" not in chat(two, QUESTION)[-1]["html"]
    give(two, 1, _1="Finance")
    html = chat(two, QUESTION)[-1]["html"]
    assert "I could not find an answer" in html
    give(two, 2, _1="HR")
    assert "19 vacation" in chat(two, QUESTION)[-1]["html"]


def test_settings_are_shown_again(two: TestClient) -> None:
    change(two, **only(("Department", "=", "HR"), ("Valid until", ">=", "today"), missing=True))
    page = two.get("/assistants/1/settings").text
    assert re.findall(r'name="filter_value" value="(.*?)"', page) == ["HR", "today", "", ""]
    assert "<option selected>Department</option>" in page
    assert '<option value="&gt;=" selected>' in page
    assert re.search(r'name="filter_missing" checked', page)


def test_label_that_is_gone_opens_nothing(two: TestClient) -> None:
    change(two, **only(("Department", "=", "HR"), missing=True))
    assert "no longer fit" not in two.get("/assistants/1/settings").text
    two.post("/labels/1/delete")
    assert "I could not find an answer" in chat(two, QUESTION)[-1]["html"]
    page = two.get("/assistants/1/settings").text
    assert "No chosen knowledge base has the label “Department”." in page


def test_search_page_and_api_use_conditions(two: TestClient) -> None:
    assert passages(look(two, QUESTION, 1, **HR)) == [ALLOWED]
    reader = Program(two, new_key(two, "/knowledge/1"))

    def files(*lines: str, **more: Any) -> Any:
        answer = reader.post("/search", json={"question": QUESTION, "filter": lines} | more).json()
        return [item["file"] for item in answer["passages"]] if "passages" in answer else answer

    assert files("Department = HR", "Valid until>=today") == ["leave.txt"]
    assert files("Author != Mira Holm", filter_missing=True) == ["old.txt"]
    assert "Write each condition like" in str(files("Department"))
    assert "No chosen knowledge base has the label" in str(files("Country = DE"))


def test_filter_is_the_reason_for_a_bad_answer(two: TestClient) -> None:
    change(two, **HR)
    link = why(two, chat(two, QUESTION)[-1])
    page = explain(two, link, "19 vacation days a year")
    assert failed_step(page) == 1
    assert "The assistant used only files where “Department is HR”." in page
    assert "The file “old.txt” is not one of them." in page
    assert "Check the label “Department” of the file." in page
    give(two, 2, _1="HR")
    assert "If the labels of the file were changed after this answer" in explain(
        two, link, "19 vacation days a year"
    )
    give(two, 2, _1="Finance")
    change(two)
    assert "The settings have changed since this answer." in explain(
        two, link, "19 vacation days a year"
    )


def test_a_thousand_files_are_filtered_in_time(two: TestClient, db: Connection) -> None:
    db.execute(
        "INSERT INTO document (knowledge_base_id, name, kind, size, status)"
        " SELECT 1, 'File ' || n, 'txt', n, 'ready' FROM generate_series(1, 1000) AS n"
    )
    db.execute(
        "INSERT INTO document_label (document_id, label_id, value, written)"
        " SELECT id, 1, 'Finance', FALSE FROM document WHERE id > 2"
    )
    fields = only(("Department", "=", "HR"), ("Valid until", ">=", "today"))
    start = time.perf_counter()
    assert passages(try_search(two, QUESTION, **fields)) == [ALLOWED]
    assert time.perf_counter() - start < 1
