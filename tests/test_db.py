import sqlite3
from pathlib import Path

import pytest

from ragitup.db import connect, migrate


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
