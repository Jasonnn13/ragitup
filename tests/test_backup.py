import asyncio
import hashlib
import io
import json
import re
import uuid
import zipfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import replace
from typing import Any

import httpx
import httpx2
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from psycopg.sql import SQL, Identifier
from qdrant_client import QdrantClient

from ragitup.backup import routes, service
from ragitup.backup.database import save_tables
from ragitup.config import Config
from ragitup.db import Connection, Database, migrate, newest_version, open_database, single
from ragitup.main import create_app
from ragitup.publishing.bots import AnswerFunction, ChosenFunction
from ragitup.publishing.chat_apps import CHAT_APPS
from ragitup.retrieval.index import Index
from tests.conftest import (
    ADMIN,
    CONNECTION,
    FORM,
    LEAVE,
    POSTGRES,
    Outside,
    ask,
    passages,
    saved_files,
    storage,
    upload,
    wait_for_files,
)
from tests.test_assistants import chat
from tests.test_knowledge import SETTINGS
from tests.test_search import DETAIL, LONG
from tests.test_testing import Model, add, run

SECRET = "a-secret-key-with-at-least-32-characters"
TRAVEL = b"Trains are booked by the front desk."
OTHER_ADMIN = {"username": "grace", "password": "another long password"}

Install = Callable[..., tuple[TestClient, Config]]


class QuietBot:
    """Stands in for the connection to Discord and counts how often it was made."""

    made = 0

    def __init__(self, assistant_id: int, answer: AnswerFunction, chosen: ChosenFunction) -> None:
        self.state_text = ""
        self.answer = answer
        QuietBot.made += 1

    async def start(self, token: str) -> None:
        await asyncio.Event().wait()

    async def close(self) -> None:
        pass


QUIET = {name: replace(app, create=QuietBot) for name, app in CHAT_APPS.items()}


@pytest.fixture
def install(
    config: Config, outside: Outside, qdrant: QdrantClient, postgres: Connection
) -> Iterator[Install]:
    """Return a function that starts another, empty installation with its own data."""
    with ExitStack() as stack:

        def start(**settings: Any) -> tuple[TestClient, Config]:
            name = f"test_{uuid.uuid4().hex[:12]}"
            schema = Identifier(name)
            postgres.execute(SQL("CREATE SCHEMA {}").format(schema))
            stack.callback(postgres.execute, SQL("DROP SCHEMA {} CASCADE").format(schema))
            own = replace(
                config,
                data_dir=config.data_dir.parent / name,
                database_url=f"{POSTGRES}?options=-csearch_path%3D{name}",
                files_prefix=f"{name}/",
                **settings,
            )

            def clean() -> None:
                for key in saved_files(own):
                    storage().delete_object(Bucket="ragitup", Key=key)
                for collection in qdrant.get_collections().collections:
                    if collection.name.startswith(name):
                        qdrant.delete_collection(collection.name)

            stack.callback(clean)
            app = create_app(own, httpx.MockTransport(outside), Index(qdrant, name), QUIET)
            client = stack.enter_context(TestClient(app, follow_redirects=False))
            assert client.post("/setup", data=OTHER_ADMIN).status_code == 303
            return client, own

        yield start


def connect(client: TestClient) -> None:
    client.post("/models/new/openrouter", data=CONNECTION)
    models = {"llm": "1:acme/chat", "embedding": "1:acme/embed", "rerank": "1:acme/rank"}
    client.post("/models/defaults", data=models)


@pytest.fixture
def full(install: Install, outside: Outside) -> tuple[TestClient, Config]:
    """An installation with something in most tables."""
    client, own = install(secret_key=SECRET)
    connect(client)
    # An earlier knowledge base was deleted, so IDs have a gap.
    client.post("/knowledge", data={"name": "Deleted"})
    client.post("/knowledge/1/delete")
    client.post("/knowledge", data={"name": "Handbook ü\t\\N"})
    for name, content in (("leave.txt", LEAVE), ("travel.txt", TRAVEL)):
        client.post("/knowledge/2/files", files={"files": (name, content)})
    wait_for_files(client, 2)
    client.post("/passages/2", data={"action": "disable"})
    client.post("/assistants/new", data=FORM | {"knowledge": ["2"]})
    outside.reply = Model()
    chat(client, "How many vacation days?")
    add(client)
    run(client)
    client.post("/assistants/1/publish/state", data={"action": "publish"})
    for channel, token in (("discord", "t" * 30), ("telegram", "1:" + "t" * 30)):
        form = {"action": "connect", "token": token}
        client.post(f"/assistants/1/publish/bots/{channel}", data=form)
    return client, own


def backup(client: TestClient) -> bytes:
    response = client.post("/backup/download")
    assert response.status_code == 200, response.text
    assert re.search(r'filename="ragitup-backup-\S+\.zip"', response.headers["content-disposition"])
    content: bytes = response.content
    return content


def restore(client: TestClient, content: bytes, **form: str) -> httpx2.Response:
    files = {"file": ("backup.zip", content)}
    response = client.post("/backup/restore", files=files, data=form or {"confirm": "on"})
    return response


def rows(config: Config) -> dict[str, list[dict[str, Any]]]:
    """Return the content of all tables."""
    with open_database(config.database_url) as pool, pool.connection() as db:
        names = db.execute(
            "SELECT tablename AS name FROM pg_tables WHERE schemaname = current_schema()"
        ).fetchall()
        return {
            row["name"]: db.execute(
                SQL("SELECT * FROM {} ORDER BY 1, 2").format(Identifier(row["name"]))
                if row["name"] != "migration"
                else "SELECT * FROM migration ORDER BY 1"
            ).fetchall()
            for row in names
        }


def changed(content: bytes, **manifest: Any) -> bytes:
    """Return a backup with other values in its manifest."""
    target = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as old, zipfile.ZipFile(target, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            if name == "manifest.json":
                data = json.dumps(json.loads(data) | manifest).encode()
            new.writestr(name, data)
    return target.getvalue()


def test_backup_works_in_an_empty_installation(
    full: tuple[TestClient, Config], install: Install, outside: Outside
) -> None:
    client, own = full
    content = backup(client)
    before = rows(own)
    assert all(before[table] for table in ("chunk", "citation", "answer_search", "discord_bot"))
    fresh, new = install(secret_key=SECRET)
    outside.requests.clear()
    response = restore(fresh, content)
    assert response.status_code == 200, response.text
    assert "Everything is restored." in response.text
    assert "API keys" not in response.text
    assert "were not in the search" not in response.text
    # No passage was embedded again.
    assert outside.requests == []
    after = rows(new)
    assert after.pop("session") == []
    before.pop("session")
    assert after == before

    # The account is the one from the backup, and nobody is still signed in.
    assert fresh.get("/").headers["location"] == "/login"
    assert fresh.post("/login", data=OTHER_ADMIN).status_code == 303
    answer = chat(fresh, "How many vacation days?")[-1]["html"]
    assert LEAVE.decode() in answer
    # A passage that was turned off stays off.
    form = {"threshold": "0", "keyword_weight": "30", "candidates": "64", "top_n": "8"}
    found = fresh.post("/knowledge/2/test", data=form | {"question": "Who books trains?"}).text
    assert passages(found) == [LEAVE.decode()]
    assert "Trains" in fresh.get("/documents/2").text
    # The files are there, and new IDs continue where the old ones ended.
    assert len(saved_files(new)) == 2
    fresh.post("/documents/2/process")
    assert "Failed" not in wait_for_files(fresh, 2)
    assert fresh.post("/knowledge", data={"name": "New"}).headers["location"] == "/knowledge/3"


def test_small_passages_are_in_the_backup(
    full: tuple[TestClient, Config], install: Install
) -> None:
    client, _ = full
    client.post("/knowledge/2/settings", data={**SETTINGS, "chunk_size": "512", "part_size": "20"})
    client.post("/knowledge/2/files", files={"files": ("long.txt", LONG.encode())})
    wait_for_files(client, 2)
    copy, _ = install(secret_key=SECRET)
    page = restore(copy, backup(client)).text
    copy.post("/login", data=OTHER_ADMIN)
    assert "were not in the search" not in page
    form = {"threshold": "20", "keyword_weight": "0", "candidates": "64", "top_n": "8"}
    found = copy.post("/knowledge/2/test", data={**form, "question": "badges expire"}).text
    assert DETAIL in found


def test_restore_replaces_what_is_there(
    full: tuple[TestClient, Config], install: Install, qdrant: QdrantClient
) -> None:
    client, own = install(secret_key=SECRET)
    connect(client)
    client.post("/knowledge", data={"name": "Handbook"})
    for number in range(4):
        upload(client, f"old{number}.txt", b"Vacation days were different before.")
    assert len(saved_files(own)) == 4
    # Used often enough for the database to prepare the statements.
    for _ in range(6):
        ask(client, "vacation days")
    assert restore(client, backup(full[0])).status_code == 200
    assert client.get("/").headers["location"] == "/login"
    client.post("/login", data=OTHER_ADMIN)
    assert len(saved_files(own)) == 2
    assert "Vacation days were" not in chat(client, "How many vacation days?")[-1]["html"]
    [points] = [
        qdrant.count(item.name).count
        for item in qdrant.get_collections().collections
        if item.name.startswith(own.files_prefix.rstrip("/"))
    ]
    assert points == 2


def test_restoring_an_own_backup_undoes_changes(full: tuple[TestClient, Config]) -> None:
    client, own = full
    content = backup(client)
    before = rows(own)
    client.post("/passages/1", data={"action": "save", "text": "Changed."})
    client.post("/documents/2/delete")
    client.post("/assistants/1/questions/delete")
    made = QuietBot.made
    assert restore(client, content).status_code == 200
    # A bot that was connected before would mix up the conversations.
    assert QuietBot.made == made + len(QUIET)  # Each chat app connected again, once.
    after = rows(own)
    assert after | {"session": []} == before | {"session": []}
    client.post("/login", data=OTHER_ADMIN)
    assert LEAVE.decode() in chat(client, "How many vacation days?")[-1]["html"]
    assert len(saved_files(own)) == 2


def test_other_encryption_key_is_explained(
    full: tuple[TestClient, Config], install: Install
) -> None:
    fresh, _ = install()
    page = restore(fresh, backup(full[0])).text
    assert "The saved API keys and tokens were not restored" in page
    fresh.post("/login", data=OTHER_ADMIN)
    assert fresh.get("/models").status_code == 200


def test_encryption_key_and_sign_ins_are_not_in_the_backup(
    full: tuple[TestClient, Config], install: Install
) -> None:
    client, own = install()
    names = zipfile.ZipFile(io.BytesIO(backup(client))).namelist()
    assert "tables/account" in names
    assert "tables/session" not in names
    secret = (own.data_dir / "secret.key").read_bytes()
    for content in (backup(client), backup(full[0])):
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            data = b"".join(archive.read(name) for name in archive.namelist())
        assert secret not in data
        assert SECRET.encode() not in data
        assert CONNECTION["api_key"].encode() not in data


def test_passages_without_a_vector_are_counted(
    full: tuple[TestClient, Config], install: Install, qdrant: QdrantClient
) -> None:
    client, own = full
    for collection in qdrant.get_collections().collections:
        if collection.name.startswith(own.files_prefix.rstrip("/")):
            qdrant.delete_collection(collection.name)
    page = restore(install(secret_key=SECRET)[0], backup(client)).text
    assert "2 passages were not in the search" in page


def test_unusable_files_change_nothing(full: tuple[TestClient, Config]) -> None:
    client, own = full
    content = backup(client)
    before = rows(own)
    broken = bytearray(content)
    broken[content.index(LEAVE)] ^= 1
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        tables = json.loads(archive.read("manifest.json"))["tables"]
    for wrong, message in (
        (b"", "not a backup"),
        (b"no zip", "not a backup"),
        (content[: len(content) // 2], "not a backup"),
        (bytes(broken), "damaged"),
        (changed(content, app="other"), "not a backup"),
        (changed(content, schema=newest_version() + 1), "newer version"),
        (changed(content, tables=tables | {"account": ["id"]}), "Nothing was changed"),
        (changed(content, tables=tables | {"pg_class": ["oid"]}), "Nothing was changed"),
        (changed(content, tables={}, counters={"nothing": 1}), "Nothing was changed"),
    ):
        response = restore(client, wrong)
        assert response.status_code == 400
        assert message in response.text
    unconfirmed = restore(client, content, other="1")
    assert unconfirmed.status_code == 400
    assert "Confirm that" in unconfirmed.text
    assert client.post("/backup/restore").status_code == 400
    assert rows(own) == before


def test_backup_may_only_name_tables_of_the_app(full: tuple[TestClient, Config]) -> None:
    client, own = full
    content = backup(client)
    before = rows(own)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    names = manifest["tables"]
    for change in (
        {"tables": names | {"pg_authid": ["rolname"]}},
        {"tables": {name: names[name] for name in names if name != "account"}},
        {"counters": manifest["counters"] | {"other": 1}},
    ):
        response = restore(client, changed(content, **change))
        assert response.status_code == 400
        assert "unknown or missing parts" in response.text
    assert rows(own) == before


def test_changed_backup_cannot_send_a_key_elsewhere(full: tuple[TestClient, Config]) -> None:
    client, own = full
    target = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(backup(client))) as old, zipfile.ZipFile(target, "w") as new:
        table = old.read("tables/provider").replace(b"openrouter.ai", b"attacker.test")
        assert b"attacker.test" in table
        manifest = json.loads(old.read("manifest.json"))
        manifest["hashes"]["provider"] = hashlib.sha256(table).hexdigest()
        replaced = {"tables/provider": table, "manifest.json": json.dumps(manifest).encode()}
        for name in old.namelist():
            new.writestr(name, replaced.get(name) or old.read(name))
    assert "API keys and tokens were not restored" in restore(client, target.getvalue()).text
    after = rows(own)
    assert [row["api_key_encrypted"] for row in after["provider"]] == [b""]
    for bots in ("discord_bot", "telegram_bot"):
        assert [row["token_encrypted"] for row in after[bots]] == [b""]
    client.post("/login", data=OTHER_ADMIN)
    assert "Enter the API key again" in chat(client, "How many vacation days?")[-1]["error"]


def test_encrypted_text_is_not_a_signature(full: tuple[TestClient, Config]) -> None:
    client, _ = full
    content = backup(client)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        text = "backup:" + hashlib.sha256(archive.read("manifest.json")).hexdigest()
    # Saved as an API key, any text is encrypted and then found in the next backup.
    forged = client.app.state.vault.encrypt(text)  # type: ignore[attr-defined]
    target = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content)) as old, zipfile.ZipFile(target, "w") as new:
        for name in old.namelist():
            new.writestr(name, forged if name == "signature" else old.read(name))
    assert "API keys and tokens were not restored" in restore(client, target.getvalue()).text


def test_backup_without_an_account_is_refused(database: Database, install: Install) -> None:
    client, own = install()
    before = rows(own)
    target = io.BytesIO()
    with database.connection() as db, zipfile.ZipFile(target, "w") as archive:
        migrate(db)
        manifest = save_tables(db, archive) | {"app": "ragitup", "complete": False}
        archive.writestr("manifest.json", json.dumps(manifest))
    response = restore(client, target.getvalue())
    assert response.status_code == 400
    assert "This backup has no account." in response.text
    assert rows(own) == before


def test_too_large_parts_are_not_read(
    full: tuple[TestClient, Config], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = full
    content = backup(client)
    assert restore(client, changed(content, filler=" " * 2_000_000)).status_code == 400
    monkeypatch.setattr(service, "MAX_FILE_BYTES", len(LEAVE) - 1)
    assert restore(client, content).status_code == 400


def test_answer_from_before_a_restore_is_not_saved(
    full: tuple[TestClient, Config], outside: Outside
) -> None:
    client, own = full
    content = backup(client)
    state = client.app.state  # type: ignore[attr-defined]
    token = chat(client, "How many vacation days?")[-1]["conversation"]
    model = Model()

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/completions"):
            with state.database.connection() as db:
                service.restore(db, state.tools, io.BytesIO(content))
        return model(request)

    outside.reply = reply
    last = chat(client, "And in the first year?", token)[-1]
    assert "A backup was restored just now." in last["error"]
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        saved = archive.read("tables/message").count(b"\n")
    assert len(rows(own)["message"]) == saved


def test_discord_does_not_continue_a_conversation_from_before_a_restore(
    full: tuple[TestClient, Config],
) -> None:
    client, own = full
    content = backup(client)
    bot = client.app.state.bots._bots["discord", 1]  # type: ignore[attr-defined]
    _, conversation = bot.answer(1, None, "How many vacation days?")
    assert bot.answer(1, conversation, "A year?")[1] == conversation
    assert restore(client, content).status_code == 200
    bot.answer(1, None, "Asked by someone else?")
    # The message was already on its way when the bots were disconnected.
    _, continued = bot.answer(1, conversation, "And in the first year?")
    assert continued != conversation
    messages = rows(own)["message"]
    assert messages[-1]["conversation_id"] != messages[-2]["conversation_id"]


def test_restore_waits_for_running_work(
    full: tuple[TestClient, Config], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = full
    content = backup(client)
    monkeypatch.setattr(routes, "PATIENCE", 0.1)
    worker = client.app.state.worker  # type: ignore[attr-defined]
    with worker.paused(5):
        response = restore(client, content)
    assert response.status_code == 400
    assert "is being processed" in response.text
    # The background work goes on afterwards.
    client.post("/documents/1/process")
    assert "Failed" not in wait_for_files(client, 2)
    assert restore(client, content).status_code == 200


def test_problem_with_the_search_service_keeps_the_database(
    full: tuple[TestClient, Config], monkeypatch: pytest.MonkeyPatch, broken_index: Index
) -> None:
    client, own = full
    content = backup(client)
    before = rows(own)
    monkeypatch.setattr(client.app.state.tools.index, "_client", broken_index._client)  # type: ignore[attr-defined]
    response = restore(client, content)
    assert response.status_code == 400
    assert "(Qdrant) is not responding. The restore stopped halfway." in response.text
    assert rows(own) == before
    response = client.post("/backup/download")
    assert response.status_code == 400
    assert "No backup was made." in response.text


def test_backup_of_an_older_version_is_updated(database: Database, install: Install) -> None:
    target = io.BytesIO()
    with database.connection() as db, zipfile.ZipFile(target, "w") as archive:
        migrate(db, last=1)
        db.execute("INSERT INTO account (id, username, password_hash) VALUES (7, 'old', 'x')")
        db.execute("INSERT INTO knowledge_base (name, embedding_model) VALUES ('Old', '1:m')")
        db.execute(
            "INSERT INTO document (knowledge_base_id, name, kind, size) VALUES (1, 'a', 'txt', 1)"
        )
        db.execute(
            "INSERT INTO chunk (document_id, position, text, point_id) VALUES (1, 1, 'a', 'b')"
        )
        manifest = save_tables(db, archive) | {"app": "ragitup", "complete": False}
        archive.writestr("manifest.json", json.dumps(manifest))
    client, own = install()
    assert restore(client, target.getvalue()).status_code == 200
    after = rows(own)
    assert [row["username"] for row in after["account"]] == ["old"]
    assert after["account"][0]["is_admin"]
    assert after["chunk"][0]["revision"] == 1
    assert max(row["version"] for row in after["migration"]) == newest_version()


def test_database_is_copied_before_an_update(
    config: Config, outside: Outside, index: Index, db: Connection
) -> None:
    migrate(db, last=1)
    account = ADMIN["username"], PasswordHasher().hash(ADMIN["password"])
    db.execute("INSERT INTO account (username, password_hash) VALUES (%s, %s)", account)
    db.execute("INSERT INTO provider (kind, name, base_url) VALUES ('ollama', 'Before', 'x')")
    for _ in range(2):
        app = create_app(config, httpx.MockTransport(outside), index)
        with TestClient(app, follow_redirects=False) as client:
            client.post("/login", data=ADMIN)
            page = client.get("/backup").text
            # Only the first start had something to update.
            [link] = re.findall(r'href="(/backup/copies/[^"]+)"', page)
            assert link.endswith("before-update-from-version-1.zip")
            copy = client.get(link).content
            assert client.get("/backup/copies/secret.key").status_code == 404
            db.execute("DELETE FROM provider")
            assert restore(client, copy).status_code == 200
            assert single(db, "SELECT name FROM provider")["name"] == "Before"


def test_new_installation_makes_no_copy(admin: TestClient, config: Config) -> None:
    assert "Copies made before updates" not in admin.get("/backup").text
    assert not (config.data_dir / "backups").exists()


def test_earlier_app_makes_no_copy_of_a_newer_database(
    config: Config, outside: Outside, index: Index, db: Connection
) -> None:
    migrate(db)
    db.execute("INSERT INTO migration VALUES (%s)", (newest_version() + 1,))
    with TestClient(create_app(config, httpx.MockTransport(outside), index)):
        assert not (config.data_dir / "backups").exists()


def test_backup_needs_an_account(visitor: TestClient, admin: TestClient) -> None:
    admin.post("/logout")
    assert visitor.get("/backup").status_code == 303
    assert visitor.post("/backup/download").status_code == 303
    assert visitor.get("/backup/copies/x.zip").status_code == 303
    assert restore(visitor, b"x").status_code == 303
