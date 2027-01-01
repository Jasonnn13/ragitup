"""The PostgreSQL database: its connections, and the numbered SQL files that create its tables."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import psycopg
from psycopg.abc import Buffer
from psycopg.rows import dict_row
from psycopg.types.string import StrDumper
from psycopg_pool import ConnectionPool

from ragitup.characters import without_halves

MIGRATIONS = Path(__file__).parent / "migrations"

Row = dict[str, Any]
# Statements outside "with db.transaction():" are saved at once.
Connection = psycopg.Connection[Row]
Database = ConnectionPool[Connection]


class _Text(StrDumper):
    """Repairs what PostgreSQL refuses and some files contain: NUL and half characters."""

    def dump(self, obj: str) -> Buffer | None:
        return super().dump(without_halves(obj.replace("\0", "")))


def open_database(url: str) -> Database:
    """Return a pool of connections. Use it in a "with" statement, which closes them."""
    return ConnectionPool(
        url,
        connection_class=Connection,
        kwargs={"autocommit": True, "row_factory": dict_row},
        configure=lambda db: db.adapters.register_dumper(str, _Text),
        # Replaces connections that broke because the database was restarted.
        check=ConnectionPool.check_connection,
        min_size=1,
        max_size=50,
        timeout=10,
        # The time between attempts keeps doubling, so start over soon.
        reconnect_timeout=10,
        open=False,
    )


def newest_version() -> int:
    return max(_version(file) for file in MIGRATIONS.glob("*.sql"))


def schema_version(db: Connection) -> int:
    """Return the number of the last SQL file that was applied, or 0 for an empty database."""
    if single(db, "SELECT to_regclass('migration') AS name")["name"] is None:
        return 0
    version: int = single(db, "SELECT coalesce(max(version), 0) AS version FROM migration")[
        "version"
    ]
    return version


def migrate(db: Connection, directory: Path = MIGRATIONS, last: int | None = None) -> None:
    """Apply each numbered SQL file that is newer than the database, one transaction per file.

    Stop after the file with the last number, if one is given.
    """
    db.execute("CREATE TABLE IF NOT EXISTS migration (version INTEGER PRIMARY KEY)")
    current = schema_version(db)
    for file in sorted(directory.glob("*.sql")):
        version = _version(file)
        if version <= current or (last is not None and version > last):
            continue
        with db.transaction():
            db.execute(file.read_text(encoding="utf-8"))
            db.execute("INSERT INTO migration VALUES (%s)", (version,))


def _version(file: Path) -> int:
    return int(file.name.split("_")[0])


def single(
    db: Connection, sql: str, values: Sequence[object] | Mapping[str, object] | None = None
) -> Row:
    """Return the row of a statement that always gives one, such as a count or a new ID."""
    row = db.execute(sql, values).fetchone()
    assert row is not None  # noqa: S101
    return row


def generation(db: Connection) -> int:
    """Return a number that changes when a restored backup replaces everything.

    IDs from before that can then belong to something else.
    """
    number: int = single(db, "SELECT current_schema()::regnamespace::oid::bigint AS id")["id"]
    return number


def as_text(column: str) -> str:
    """Return SQL that shows a column with Unix time as text."""
    return f"to_char(to_timestamp({column}) AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"
