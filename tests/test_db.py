import shutil
import sqlite3
from pathlib import Path

import pytest

from ragitup.db import MIGRATIONS, connect, migrate
from ragitup.providers.store import (
    add_connection,
    delete_connection,
    get_default_models,
    list_connections,
)


def tables(connection: sqlite3.Connection) -> set[str]:
    return {row["name"] for row in connection.execute("SELECT name FROM sqlite_master")}


def test_migrations_run_once_and_can_be_repeated(tmp_path: Path) -> None:
    connection = connect(tmp_path / "test.db")
    migrate(connection)
    migrate(connection)
    assert {"account", "session"} <= tables(connection)
    connection.close()


def test_failed_migration_leaves_the_database_unchanged(tmp_path: Path) -> None:
    (tmp_path / "0001_good.sql").write_text("CREATE TABLE good (id INTEGER);")
    (tmp_path / "0002_bad.sql").write_text("CREATE TABLE half (id INTEGER); NOT SQL;")
    connection = connect(tmp_path / "test.db")
    with pytest.raises(sqlite3.Error):
        migrate(connection, tmp_path)
    assert tables(connection) == {"good"}
    assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
    connection.close()


def test_models_chosen_before_several_connections_keep_working(tmp_path: Path) -> None:
    older = tmp_path / "older"
    older.mkdir()
    for file in MIGRATIONS.glob("000[1-6]_*.sql"):
        shutil.copy(file, older)
    connection = connect(tmp_path / "test.db")
    migrate(connection, older)
    connection.executescript(
        """
        INSERT INTO provider (id, name, api_key_encrypted) VALUES (1, 'Work', x'01');
        INSERT INTO default_model VALUES ('llm', 1, 'acme/chat'), ('embedding', 1, 'acme/embed');
        INSERT INTO knowledge_base (name, embedding_model) VALUES ('Handbook', 'acme/embed');
        """
    )
    columns = connection.execute("PRAGMA table_info(assistant)").fetchall()
    empty = {
        row["name"]: 0 if row["type"] == "INTEGER" else "" for row in columns if row["notnull"]
    }
    for name, llm, rerank_model in (("A", "acme/other", ""), ("B", "", "r")):
        values = empty | {"name": name, "llm": llm, "rerank_model": rerank_model}
        marks = ", ".join("?" * len(values))
        connection.execute(
            f"INSERT INTO assistant ({', '.join(values)}) VALUES ({marks})",  # noqa: S608
            list(values.values()),
        )
    connection.commit()
    migrate(connection)

    def rows(query: str) -> list[tuple[object, ...]]:
        return [tuple(row) for row in connection.execute(query)]

    assert rows("SELECT * FROM provider") == [
        (1, "openrouter", "Work", "https://openrouter.ai/api/v1", b"\x01")
    ]
    assert get_default_models(connection) == {"llm": "1:acme/chat", "embedding": "1:acme/embed"}
    assert rows("SELECT embedding_model FROM knowledge_base") == [("1:acme/embed",)]
    assert rows("SELECT llm, rerank_model FROM assistant") == [("1:acme/other", ""), ("", "1:r")]
    delete_connection(connection, 1)
    add_connection(connection, "openai", "OpenAI", "https://api.openai.com/v1", None)
    assert [row["id"] for row in list_connections(connection)] == [2]
    connection.close()
