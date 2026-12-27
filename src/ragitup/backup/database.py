"""Saves the database into a zip file and replaces it with one, whatever its version was."""

from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from psycopg.sql import SQL, Composed, Identifier

from ragitup.db import Connection, migrate, newest_version, schema_version, single

# The version is created again by the migrations. Nobody should stay signed in after a restore.
_LEFT_OUT = {"migration", "session"}
_BLOCK = 1024 * 1024


class BackupError(Exception):
    """The file cannot be used. The message is shown on the page."""


def save_tables(db: Connection, archive: ZipFile) -> dict[str, Any]:
    """Write all rows in the caller's transaction. Return what load_tables needs to know."""
    tables = {}
    for table in _tables(db):
        columns = db.execute(SQL("SELECT * FROM {} LIMIT 0").format(Identifier(table))).description
        tables[table] = [column.name for column in columns or []]
        query = _copy(table, tables[table], SQL("TO STDOUT"))
        entry = ZipInfo(_entry(table))
        entry.compress_type = ZIP_DEFLATED
        with (
            archive.open(entry, "w", force_zip64=True) as file,
            db.cursor() as cursor,
            cursor.copy(query) as copy,
        ):
            for block in copy:
                file.write(block)
    return {"schema": schema_version(db), "tables": tables, "counters": _counters(db)}


def load_tables(db: Connection, archive: ZipFile, manifest: dict[str, Any]) -> None:
    """Replace the whole database in the caller's transaction."""
    if manifest["schema"] > newest_version():
        raise BackupError("This backup is from a newer version of RagItUp. Update the app first.")
    schema = Identifier(single(db, "SELECT current_schema() AS name")["name"])
    db.execute(SQL("DROP SCHEMA {} CASCADE").format(schema))
    db.execute(SQL("CREATE SCHEMA {}").format(schema))
    # The rows fit the version that they were saved with. Later migrations then change them.
    migrate(db, last=manifest["schema"])
    for table, columns in manifest["tables"].items():
        with (
            archive.open(_entry(table)) as file,
            db.cursor() as cursor,
            cursor.copy(_copy(table, columns, SQL("FROM STDIN"))) as copy,
        ):
            while block := file.read(_BLOCK):
                copy.write(block)
    for counter, last in manifest["counters"].items():
        db.execute("SELECT setval(format('%%I', %s::text)::regclass, %s)", (counter, last))
    migrate(db)


def _tables(db: Connection) -> list[str]:
    # A table is created after those it refers to, so this is also an order for loading them.
    rows = db.execute(
        "SELECT relname FROM pg_class"
        " WHERE relkind = 'r' AND relnamespace = current_schema()::text::regnamespace ORDER BY oid"
    )
    return [row["relname"] for row in rows if row["relname"] not in _LEFT_OUT]


def _counters(db: Connection) -> dict[str, int]:
    """Return the last number of each ID and revision, because none may be used again."""
    rows = db.execute(
        "SELECT sequencename, last_value FROM pg_sequences"
        " WHERE schemaname = current_schema() AND last_value IS NOT NULL"
    )
    return {row["sequencename"]: row["last_value"] for row in rows}


def _copy(table: str, columns: list[str], direction: SQL) -> Composed:
    names = SQL(", ").join(map(Identifier, columns))
    return SQL("COPY {} ({}) {}").format(Identifier(table), names, direction)


def _entry(table: str) -> str:
    return f"tables/{table}"
