import shutil
import threading
import time
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from ragitup.accounts.store import account_exists, add_first_account
from ragitup.db import MIGRATIONS, Connection, Database, migrate, single
from ragitup.jobs import store as jobs
from ragitup.knowledge import store as knowledge
from ragitup.providers.store import add_connection, delete_connection, list_connections


def tables(db: Connection) -> set[str]:
    query = "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
    return {row["tablename"] for row in db.execute(query)}


@pytest.mark.empty_database
def test_migrations_run_once_and_can_be_repeated(db: Connection) -> None:
    migrate(db)
    migrate(db)
    assert {"account", "session"} <= tables(db)


@pytest.mark.empty_database
def test_failed_migration_leaves_the_database_unchanged(db: Connection, tmp_path: Path) -> None:
    (tmp_path / "0001_good.sql").write_text("CREATE TABLE good (id INTEGER);")
    (tmp_path / "0002_bad.sql").write_text("CREATE TABLE half (id INTEGER); NOT SQL;")
    with pytest.raises(psycopg.Error):
        migrate(db, tmp_path)
    assert tables(db) == {"good", "migration"}
    assert single(db, "SELECT max(version) AS version FROM migration")["version"] == 1


@pytest.mark.empty_database
def test_existing_knowledge_base_keeps_its_way_of_reading(db: Connection, tmp_path: Path) -> None:
    for file in sorted(MIGRATIONS.glob("*.sql"))[:3]:
        shutil.copy(file, tmp_path)
    migrate(db, tmp_path)
    db.execute("INSERT INTO account (username, password_hash) VALUES ('ada', 'hash')")
    db.execute("INSERT INTO knowledge_base (name, embedding_model) VALUES ('Old', '1:acme/embed')")
    migrate(db)
    knowledge.add_knowledge_base(db, 1, "New", "1:acme/embed")
    old, new = (knowledge.get_knowledge_base(db, number) for number in (1, 2))
    assert old and new
    assert (old["parser"], old["pdf_reader"]) == ("general", "fast")
    assert (new["parser"], new["pdf_reader"]) == ("general", "thorough")


def test_id_of_a_deleted_row_is_never_used_again(db: Connection) -> None:
    migrate(db)
    add_connection(db, "openai", "Work", "https://api.openai.com/v1", None)
    delete_connection(db, 1)
    add_connection(db, "openai", "Work", "https://api.openai.com/v1", None)
    assert [row["id"] for row in list_connections(db)] == [2]


def test_character_that_postgresql_refuses_is_left_out(db: Connection) -> None:
    migrate(db)
    add_first_account(db, "ada", "hash")
    knowledge.add_knowledge_base(db, 1, "Hand\0book", "1:acme/embed")
    knowledge.add_document(db, 1, "a.txt", "txt", 1)
    assert knowledge.replace_chunks(db, 1, [knowledge.NewChunk("point", "Vacation\0 days", [])])
    assert knowledge.list_knowledge_bases(db, 1)[0]["name"] == "Handbook"
    assert knowledge.list_chunks(db, 1, "", 10, 0)[0][0]["text"] == "Vacation days"


def test_only_one_of_two_setups_at_the_same_moment_succeeds(
    database: Database, db: Connection
) -> None:
    migrate(db)
    added: list[int | None] = []

    def second() -> None:
        with database.connection() as other:
            added.append(add_first_account(other, "eve", "hash"))

    thread = threading.Thread(target=second)
    with db.transaction():
        assert add_first_account(db, "ada", "hash") == 1
        thread.start()
        time.sleep(0.2)
    thread.join(timeout=10)
    assert added == [None]
    assert account_exists(db)


def test_job_does_not_start_before_the_change_that_needs_it_is_saved(
    database: Database, db: Connection
) -> None:
    migrate(db)
    add_first_account(db, "ada", "hash")
    knowledge.add_knowledge_base(db, 1, "Handbook", "1:acme/embed")
    knowledge.add_document(db, 1, "a.txt", "txt", 1)
    jobs.enqueue(db, 1)
    names: list[str] = []

    def work() -> None:
        with database.connection() as other:
            assert jobs.start_next(other, int(time.time()))
            document = knowledge.get_document(other, 1)
            assert document
            names.append(document["name"])

    thread = threading.Thread(target=work)
    with db.transaction():
        jobs.enqueue(db, 1)
        thread.start()
        time.sleep(0.2)
        db.execute("UPDATE document SET name = 'new.txt'")
    thread.join(timeout=10)
    assert names == ["new.txt"]


def test_page_explains_that_the_database_cannot_be_used(admin: TestClient) -> None:
    admin.app.state.database.close()  # type: ignore[attr-defined]
    response = admin.get("/")
    assert response.status_code == 503
    assert "The database cannot be used right now" in response.text
