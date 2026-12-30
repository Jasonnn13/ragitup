"""Saves the database into a zip file and replaces it with one, whatever its version was."""

import hashlib
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from psycopg.sql import SQL, Composed, Identifier

from ragitup.db import Connection, migrate, newest_version, schema_version, single

# The version is created again by the migrations. After a restore, nobody should be signed in,
# and no link to choose a password should work.
_LEFT_OUT = {"migration", "session", "account_link"}
_BLOCK = 1024 * 1024
_SEQUENCES = (
    "SELECT sequencename AS name, last_value AS last FROM pg_sequences"
    " WHERE schemaname = current_schema()"
)


class BackupError(Exception):
    """The file cannot be used. The message is shown on the page."""


def save_tables(db: Connection, archive: ZipFile) -> dict[str, Any]:
    """Write all rows in the caller's transaction. Return what load_tables needs to know."""
    tables = {}
    hashes = {}
    for table in _tables(db):
        columns = db.execute(SQL("SELECT * FROM {} LIMIT 0").format(Identifier(table))).description
        tables[table] = [column.name for column in columns or []]
        query = _copy(table, tables[table], SQL("TO STDOUT"))
        digest = hashlib.sha256()
        entry = ZipInfo(_entry(table))
        entry.compress_type = ZIP_DEFLATED
        with (
            archive.open(entry, "w", force_zip64=True) as file,
            db.cursor() as cursor,
            cursor.copy(query) as copy,
        ):
            for block in copy:
                file.write(block)
                digest.update(block)
        hashes[table] = digest.hexdigest()
    return {
        "schema": schema_version(db),
        "tables": tables,
        "hashes": hashes,
        "counters": _counters(db),
    }


def load_tables(db: Connection, archive: ZipFile, manifest: dict[str, Any]) -> None:
    """Replace the whole database in the caller's transaction."""
    if manifest["schema"] > newest_version():
        raise BackupError("This backup is from a newer version of RagItUp. Update the app first.")
    # Answers that are being saved lock this table first. Waiting for them here avoids a deadlock.
    db.execute("LOCK TABLE message")
    schema = Identifier(single(db, "SELECT current_schema() AS name")["name"])
    db.execute(SQL("DROP SCHEMA {} CASCADE").format(schema))
    db.execute(SQL("CREATE SCHEMA {}").format(schema))
    # The rows fit the version that they were saved with. Later migrations then change them.
    migrate(db, last=manifest["schema"])
    # The app may write to every table of the server, so a changed file must not name others.
    if manifest["tables"].keys() != set(_tables(db)) or not manifest["counters"].keys() <= {
        row["name"] for row in db.execute(_SEQUENCES)
    }:
        raise BackupError("This backup has unknown or missing parts. Nothing was changed.")
    for table, columns in manifest["tables"].items():
        digest = hashlib.sha256()
        with (
            archive.open(_entry(table)) as file,
            db.cursor() as cursor,
            cursor.copy(_copy(table, columns, SQL("FROM STDIN"))) as copy,
        ):
            while block := file.read(_BLOCK):
                copy.write(block)
                digest.update(block)
        if digest.hexdigest() != manifest["hashes"][table]:
            raise BackupError("This backup is damaged. Nothing was changed.")
    for counter, last in manifest["counters"].items():
        db.execute("SELECT setval(format('%%I', %s::text)::regclass, %s)", (counter, last))
    migrate(db)
    # Without an account, the next visitor could create one and get everything.
    if db.execute("SELECT 1 FROM account").fetchone() is None:
        raise BackupError("This backup has no account. Nothing was changed.")


def _tables(db: Connection) -> list[str]:
    # A table is created after those it refers to, so this is also an order for loading them.
    rows = db.execute(
        "SELECT relname FROM pg_class"
        " WHERE relkind = 'r' AND relnamespace = current_schema()::text::regnamespace ORDER BY oid"
    )
    return [row["relname"] for row in rows if row["relname"] not in _LEFT_OUT]


def _counters(db: Connection) -> dict[str, int]:
    """Return the last number of each ID and revision, because none may be used again."""
    rows = db.execute(_SEQUENCES)
    return {row["name"]: row["last"] for row in rows if row["last"] is not None}


def _copy(table: str, columns: list[str], direction: SQL) -> Composed:
    names = SQL(", ").join(map(Identifier, columns))
    return SQL("COPY {} ({}) {}").format(Identifier(table), names, direction)


def _entry(table: str) -> str:
    return f"tables/{table}"
