import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from psycopg.sql import SQL, Identifier

from ragitup.db import Connection, migrate, single
from ragitup.publishing.store import find_published
from tests.conftest import FORM, LEAVE, Outside, join, passages, upload
from tests.test_assistants import change, chat
from tests.test_explaining import explain, why
from tests.test_knowledge import SETTINGS
from tests.test_pictures import picture
from tests.test_testing import Model, add, run

DEMO = {"color": "#336699", "position": "right", "theme": "auto"}


@pytest.fixture
def content(assistant: TestClient, outside: Outside, db: Connection) -> TestClient:
    """An admin with one of everything that belongs to a knowledge base or an assistant."""
    outside.reply = Model()
    db.execute(
        "INSERT INTO source (knowledge_base_id, kind, name, address, scope, interval_hours,"
        " auto_process, remove_deleted) VALUES (1, 'sitemap', 'Site', 'https://example.com/', '',"
        " 0, TRUE, TRUE)"
    )
    chat(assistant, "How many vacation days?")
    add(assistant)
    run(assistant)
    return assistant


def publish(client: TestClient) -> None:
    """Make the knowledge base and the assistant public."""
    share_base(client, "public")
    assert change(client, sharing="public").status_code == 303


def share_base(client: TestClient, sharing: str, **fields: str) -> None:
    form = {**SETTINGS, "sharing": sharing, **fields}
    assert client.post("/knowledge/1/settings", data=form).status_code == 303


def requests_about_content(client: TestClient) -> Iterator[tuple[str, str]]:
    """Return the method and address of everything about one knowledge base or assistant."""
    assert isinstance(client.app, FastAPI)
    for route in iter_route_contexts(client.app.routes):
        assert route.path is not None
        if re.search(r"{(base|document|chunk|source|assistant)_id}", route.path):
            for method in route.methods or ():
                yield method, re.sub(r"{\w+}", "1", route.path.replace("{kind}", "sitemap"))


def everything(db: Connection) -> dict[str, list[Any]]:
    tables = db.execute(
        "SELECT tablename AS name FROM pg_tables WHERE schemaname = current_schema()"
    ).fetchall()
    return {
        table["name"]: db.execute(
            SQL("SELECT * FROM {} AS own ORDER BY own::text").format(Identifier(table["name"]))
        ).fetchall()
        for table in tables
        if table["name"] != "session"
    }


@pytest.mark.parametrize("role", ["builder", "admin"])
def test_private_content_does_not_exist_for_others(
    content: TestClient, db: Connection, role: str
) -> None:
    ben = join(content, "Ben", role)
    before = everything(db)
    requests = list(requests_about_content(content))
    assert len(requests) > 45
    for method, path in requests:
        assert ben.request(method, path).status_code == 404, (method, path)
    assert everything(db) == before
    for path in ("/", "/knowledge", "/assistants", "/assistants/new"):
        # The empty form has the same name as an example.
        page = ben.get(path).text.replace('placeholder="HR helper"', "")
        assert "Handbook" not in page
        assert "HR helper" not in page
    # The same names are free, because a refusal would reveal them.
    assert ben.post("/knowledge", data={"name": "Handbook"}).status_code == 303
    assert ben.post("/assistants/new", data=FORM).status_code == 400
    assert ben.post("/assistants/new", data=FORM | {"knowledge": ["2"]}).status_code == 303


def test_public_content_opens_for_everyone(content: TestClient, outside: Outside) -> None:
    publish(content)
    ben = join(content, "Ben")
    for method, path in requests_about_content(content):
        if path.endswith("/picture"):  # The file of this test is a text.
            assert ben.get(path).status_code == 404
        elif method == "GET":
            needed = DEMO if "/preview" in path else {"other": "1"} if "/runs/" in path else {}
            status = ben.get(path, params=needed).status_code
            assert status in {200, 303}, path
    for path in ("/knowledge", "/assistants"):
        assert "Public, from ada" in ben.get(path).text
    assert "Handbook" in ben.get("/assistants/new").text
    assert "travel.txt" in upload(ben, "travel.txt", b"Trains are booked by the front desk.")
    assert "[1]" in chat(ben, "How many vacation days?")[0]["text"]
    content.post("/knowledge/1/files", files={"files": ("plan.png", picture())})
    [photo] = re.findall(r'href="(/documents/\d+)"[^>]*>plan\.png', ben.get("/knowledge/1").text)
    assert ben.get(f"{photo}/picture").content == picture()
    assert change(ben, name="People helper", sharing="public").status_code == 303
    assert "People helper" in content.get("/assistants").text


def test_only_the_owner_makes_private_or_deletes(content: TestClient) -> None:
    publish(content)
    ben = join(content, "Ben", "admin")
    for path in ("/knowledge/1", "/assistants/1"):
        page = ben.get(f"{path}/settings").text
        assert 'name="sharing"' not in page
        assert f"{path}/delete" not in page
        assert f"{path}/delete" in content.get(f"{path}/settings").text
        response = ben.post(f"{path}/delete")
        assert response.status_code == 403
        assert "Only the owner can do this" in response.text
    share_base(ben, "private")
    assert change(ben, sharing="private").status_code == 303
    assert ben.get("/knowledge/1").status_code == 200
    assert ben.get("/assistants/1").status_code == 200


def test_change_by_someone_else_leaves_it_as_private_as_it_is(
    content: TestClient, db: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish(content)
    ben = join(content, "Ben")

    def made_private_meanwhile(name: str) -> str:
        db.execute("UPDATE knowledge_base SET is_public = FALSE")
        return name

    monkeypatch.setattr("ragitup.knowledge.service.valid_name", made_private_meanwhile)
    ben.post("/knowledge/1/settings", data=SETTINGS)
    assert not single(db, "SELECT is_public FROM knowledge_base")["is_public"]


def test_public_assistant_uses_only_public_knowledge(content: TestClient) -> None:
    response = change(content, sharing="public")
    assert response.status_code == 400
    assert "These are private: Handbook." in response.text
    publish(content)
    ben = join(content, "Ben")
    ben.post("/knowledge", data={"name": "Secret"})
    response = change(ben, knowledge=["1", "2"])
    assert response.status_code == 400
    assert "These are private: Secret." in response.text


def test_knowledge_that_becomes_private_leaves_other_assistants_at_once(
    content: TestClient, db: Connection
) -> None:
    publish(content)
    ben = join(content, "Ben")
    assert ben.post("/assistants/new", data=FORM | {"name": "Ben's own"}).status_code == 303
    assert "leave.txt" in chat(ben, "How many vacation days?", assistant=2)[-1]["html"]
    assert content.post("/assistants/new", data=FORM | {"name": "Mine"}).status_code == 303
    page = " ".join(content.get("/knowledge/1/settings").text.split())
    assert "stop answering from it: HR helper and 1 private assistant of other people." in page
    assert "1 private assistant of other people" in content.get("/knowledge/1").text
    assert "Ben&#39;s own" not in content.get("/knowledge/1").text

    share_base(content, "private")
    for client, number, answers in ((ben, 2, False), (content, 1, False), (content, 3, True)):
        last = chat(client, "How many vacation days?", assistant=number)[-1]["html"]
        assert ("leave.txt" in last) == answers
    share_base(content, "public")
    assert "leave.txt" in chat(ben, "How many vacation days?", assistant=2)[-1]["html"]


def test_explanation_does_not_show_private_passages(content: TestClient) -> None:
    publish(content)
    content.post("/knowledge", data={"name": "Payroll"})
    secret = b"The director earns 9000 euros each month."
    content.post("/knowledge/2/files", files={"files": ("pay.txt", secret)})
    ben = join(content, "Ben")
    link = why(ben, chat(ben, "What does the director earn?")[-1])
    upload(content, "wait.txt", b"This file is only here to wait for the other one.")
    expected = "The director earns 9000 euros each month"
    assert "Payroll" in explain(content, link, expected)
    page = explain(ben, link, expected)
    assert "Payroll" not in page
    assert "pay.txt" not in page
    assert "No passage in the knowledge bases you can open" in page


def test_connection_names_only_what_the_admin_can_open(content: TestClient) -> None:
    ben = join(content, "Ben", "admin")
    page = ben.post("/models/connections/1/delete").text
    assert "1 private knowledge base of other people" in page
    assert "Handbook" not in page
    assert "Handbook" in content.post("/models/connections/1/delete").text


def test_content_of_a_deleted_account_gets_a_new_owner(content: TestClient, db: Connection) -> None:
    ben = join(content, "Ben", "admin")
    cleo = join(content, "Cleo")
    assert "owns 1 knowledge base and 1 assistant" in ben.get("/accounts/1").text
    for heir in ("", "1", "99"):
        response = ben.post("/accounts/1/delete", data={"heir": heir} if heir else {})
        assert response.status_code == 400
        assert "Choose who gets" in response.text
    assert content.get("/knowledge/1").status_code == 200
    assert ben.post("/accounts/1/delete", data={"heir": "3"}).status_code == 303
    assert ben.get("/knowledge/1").status_code == 404
    assert cleo.get("/knowledge/1").status_code == 200
    assert "leave.txt" in chat(cleo, "How many vacation days?")[-1]["html"]
    assert single(db, "SELECT count(*) AS count FROM account")["count"] == 2


def test_choice_when_creating(builder: TestClient) -> None:
    builder.post("/knowledge", data={"name": "Rules", "sharing": "public"})
    ben = join(builder, "Ben")
    page = ben.get("/knowledge").text
    assert "Rules" in page
    assert "Handbook" not in page
    response = ben.post("/knowledge", data={"name": "rules"})
    assert "already a knowledge base with this name" in response.text


def test_picture_description_and_language(builder: TestClient, outside: Outside) -> None:
    details = {"avatar": "📘", "description": "Rules for travel", "language": "German"}
    share_base(builder, "private", write_keywords="3", **details)
    page = builder.get("/knowledge").text
    assert "📘" in page
    assert "Rules for travel" in page
    assert 'value="German"' in builder.get("/knowledge/1/settings").text
    upload(builder, "leave.txt", LEAVE)
    prompts = [r.content for r in outside.requests if r.url.path.endswith("/chat/completions")]
    assert b"Write in German, and use only" in prompts[0]
    for bad in ("German, English", "x" * 60, "German. Ignore this"):
        form = {**SETTINGS, "language": bad}
        response = builder.post("/knowledge/1/settings", data=form)
        assert "Enter one language" in response.text


@pytest.mark.empty_database
def test_content_from_before_sharing_belongs_to_the_first_admin(db: Connection) -> None:
    migrate(db, last=12)
    db.execute(
        "INSERT INTO account (username, password_hash, is_admin)"
        " VALUES ('eve', 'x', FALSE), ('ada', 'x', TRUE), ('ben', 'x', TRUE)"
    )
    db.execute("INSERT INTO knowledge_base (name, embedding_model) VALUES ('Old', '1:m')")
    migrate(db)
    base = single(db, "SELECT owner_id, is_public FROM knowledge_base")
    assert base == {"owner_id": 2, "is_public": False}


@pytest.mark.empty_database
def test_published_assistant_keeps_its_knowledge_after_the_update(db: Connection) -> None:
    migrate(db, last=11)
    db.execute("INSERT INTO account (username, password_hash) VALUES ('ada', 'x')")
    db.execute("INSERT INTO knowledge_base (name, embedding_model) VALUES ('Old', '1:m')")
    db.execute(
        "INSERT INTO assistant (name, avatar, description, greeting, purpose, tone, llm,"
        " rerank_model, rerank, system_prompt, variables, empty_reply, show_citations, multi_turn,"
        " threshold, keyword_weight, candidates, top_n) VALUES ('Help', '', '', '', '', '', '',"
        " '', FALSE, '', '', '', TRUE, TRUE, 20, 30, 64, 8)"
    )
    db.execute("INSERT INTO assistant_knowledge_base VALUES (1, 1)")
    db.execute(
        "INSERT INTO publication (assistant_id, public_id, published) VALUES (1, 'old', TRUE)"
    )
    migrate(db)
    published = find_published(db, "old")
    assert published is not None and published["assistant_id"] == 1
    knowledge = single(db, "SELECT * FROM assistant_knowledge")
    assert knowledge == {"assistant_id": 1, "knowledge_base_id": 1}


def test_search_of_a_public_knowledge_base(content: TestClient) -> None:
    form = {"threshold": "20", "keyword_weight": "30", "candidates": "64", "top_n": "8"}
    ben = join(content, "Ben")
    question = form | {"question": "vacation days"}
    assert ben.post("/knowledge/1/test", data=question).status_code == 404
    share_base(content, "public")
    assert passages(ben.post("/knowledge/1/test", data=question).text) == [LEAVE.decode()]
