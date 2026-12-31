"""Names of knowledge bases and assistants: which are free, and which become free or taken."""

import threading
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from ragitup.db import Connection, migrate, single
from tests.conftest import FORM, join
from tests.test_knowledge import SETTINGS
from tests.test_sharing import share_base

BASE = ("/knowledge", {"name": "Travel"})
ASSISTANT = ("/assistants/new", FORM | {"name": "Travel"})
TABLES = {"/knowledge": "knowledge_base", "/assistants/new": "assistant"}


def names(db: Connection, table: str) -> list[str]:
    return [row["name"] for row in db.execute(f"SELECT name FROM {table} ORDER BY id")]  # noqa: S608


@pytest.mark.parametrize(("path", "form"), [BASE, ASSISTANT])
@pytest.mark.parametrize("sharing", ["private", "public"])
def test_only_one_of_several_at_the_same_moment_gets_the_name(
    assistant: TestClient, db: Connection, path: str, form: dict[str, str], sharing: str
) -> None:
    share_base(assistant, "public")
    ben = join(assistant, "Ben")
    # Different people compete for a public name, and one person for a private one.
    people = [assistant, ben] if sharing == "public" else [assistant, assistant]
    start = threading.Barrier(6)
    statuses: list[int] = []

    def create(cookies: object) -> None:
        client = TestClient(assistant.app, follow_redirects=False, cookies=cookies)  # type: ignore[arg-type]
        start.wait()
        statuses.append(client.post(path, data=form | {"sharing": sharing}).status_code)

    threads = [
        threading.Thread(target=create, args=(person.cookies,)) for person in people for _ in "123"
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert Counter(statuses) == {303: 1, 400: 5}
    assert names(db, TABLES[path]).count("Travel") == 1


@pytest.mark.parametrize(("path", "form"), [BASE, ASSISTANT])
def test_name_that_was_taken_a_moment_ago_is_explained(
    assistant: TestClient, monkeypatch: pytest.MonkeyPatch, path: str, form: dict[str, str]
) -> None:
    assert assistant.post(path, data=form).status_code == 303
    monkeypatch.setattr("ragitup.knowledge.service.is_taken", lambda *_: False)
    monkeypatch.setattr("ragitup.assistants.service.is_taken", lambda *_: False)
    # The same when an older one is renamed.
    settings = "/knowledge/1/settings" if path == "/knowledge" else "/assistants/1/settings"
    usual = SETTINGS if path == "/knowledge" else FORM
    for address, data in ((path, form), (settings, usual | {"name": "TRAVEL"})):
        response = assistant.post(address, data=data)
        assert response.status_code == 400
        assert "There is already a" in response.text


@pytest.mark.parametrize("name", ["  hand  BOOK ", "Hand\u00a0book", "Hand\tbook"])
def test_spaces_do_not_make_another_name(builder: TestClient, name: str) -> None:
    assert builder.post("/knowledge", data={"name": "Hand book"}).status_code == 303
    assert builder.post("/knowledge", data={"name": name}).status_code == 400


def test_name_does_not_reveal_what_is_private(assistant: TestClient, db: Connection) -> None:
    share_base(assistant, "public")
    assert assistant.post("/knowledge", data={"name": "Layoffs"}).status_code == 303
    ben = join(assistant, "Ben")
    # A refusal would tell Ben that the owner has a private knowledge base with this name.
    form = SETTINGS | {"name": "Layoffs"}
    assert ben.post("/knowledge/1/settings", data=form).status_code == 303
    assert names(db, "knowledge_base") == ["Layoffs", "Layoffs"]


def test_public_name_is_taken_for_everyone(assistant: TestClient, db: Connection) -> None:
    ben = join(assistant, "Ben")
    assert ben.post("/knowledge", data={"name": "handbook"}).status_code == 303
    share_base(assistant, "public")
    form = SETTINGS | {"name": "handbook", "sharing": "public"}
    response = ben.post("/knowledge/2/settings", data=form)
    assert response.status_code == 400
    assert "already a knowledge base with this name" in response.text
    assert not single(db, "SELECT is_public FROM knowledge_base WHERE id = 2")["is_public"]
    # It can stay private, or become public with another name.
    assert ben.post("/knowledge/2/settings", data=form | {"sharing": "private"}).status_code == 303
    assert ben.post("/knowledge/2/settings", data=form | {"name": "Ben's"}).status_code == 303


def test_new_owner_gets_other_names_for_what_they_have_already(
    assistant: TestClient, db: Connection
) -> None:
    ben = join(assistant, "Ben")
    for name in ("Handbook", "HANDBOOK (2)", "Travel"):
        assert ben.post("/knowledge", data={"name": name}).status_code == 303
    assert ben.post("/assistants/new", data=FORM | {"knowledge": ["2"]}).status_code == 303
    form = {"heir": "1", "confirm": "on"}
    assert assistant.post("/accounts/2/delete", data=form).status_code == 303
    assert names(db, "knowledge_base") == ["Handbook", "Handbook (3)", "HANDBOOK (2)", "Travel"]
    assert names(db, "assistant") == ["HR helper", "HR helper (2)"]


@pytest.mark.empty_database
def test_update_renames_what_has_the_same_name(db: Connection) -> None:
    migrate(db, last=34)
    db.execute("INSERT INTO account (username, password_hash) VALUES ('ada', 'x'), ('eve', 'x')")
    long = "x" * 100
    rows = [
        (1, False, "Plan"),
        (1, False, "PLAN"),
        (1, False, "plan (2)"),
        (1, False, "Plan  "),
        (1, True, "Plan"),
        (2, True, "Plan"),
        (2, False, "Plan"),
        (1, False, long),
        (1, False, long),
    ]
    for row in rows:
        db.execute(
            "INSERT INTO knowledge_base (owner_id, is_public, name, embedding_model)"
            " VALUES (%s, %s, %s, '1:m')",
            row,
        )
    migrate(db)
    assert names(db, "knowledge_base") == [
        "Plan",
        "PLAN (3)",
        "plan (2)",
        "Plan (4)",
        "Plan",  # The owner has a private one and a public one.
        "Plan (2)",
        "Plan",
        long,
        "x" * 94 + " (2)",
    ]
