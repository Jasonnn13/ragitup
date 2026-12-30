"""Moves the data of an installation from before PostgreSQL. That was one SQLite file."""

import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from psycopg.sql import SQL, Identifier

from ragitup.accounts.store import account_exists
from ragitup.db import Connection

logger = logging.getLogger(__name__)

FILE = "ragitup.db"
# The last version that used SQLite.
SCHEMA = 10
# A table comes after the tables that it refers to.
TABLES = (
    "account",
    "session",
    "provider",
    "default_model",
    "provider_model",
    "langfuse",
    "knowledge_base",
    "source",
    "sync_run",
    "document",
    "chunk",
    "job",
    "assistant",
    "assistant_knowledge_base",
    "conversation",
    "message",
    "citation",
    "publication",
    "discord_bot",
    "test_question",
    "test_run",
    "test_result",
)
_OWNED = {"knowledge_base", "assistant"}


def copy_from_sqlite(db: Connection, path: Path) -> None:
    """Copy everything into the new database, unless that is in use already or there is no file.

    The file itself stays as it is. All or nothing: after an error, the next start tries again.
    """
    if not path.exists() or account_exists(db):
        return
    with closing(sqlite3.connect(path)) as old:
        version = old.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA:
            raise RuntimeError(
                f"{path} is from an older version of RagItUp (schema {version}, not {SCHEMA})."
                " Start the last version that used SQLite once, then this one."
            )
        with db.transaction():
            for table in TABLES:
                _copy(old, db, table)
            # There was only one kind of account.
            db.execute("UPDATE account SET is_admin = TRUE")
    logger.warning("Copied the data from %s", path)


def _copy(old: sqlite3.Connection, db: Connection, table: str) -> None:
    # There was only one account, so everything belongs to it.
    owner = ", (SELECT id FROM account) AS owner_id" if table in _OWNED else ""
    rows = old.execute(f"SELECT *{owner} FROM {table}")  # noqa: S608
    columns = [column[0] for column in rows.description]
    query = SQL("COPY {} ({}) FROM STDIN").format(
        Identifier(table), SQL(", ").join(map(Identifier, columns))
    )
    with db.cursor() as cursor, cursor.copy(query) as copy:
        for row in rows:
            copy.write_row(row)
    if "id" not in columns or table == "langfuse":
        return
    # IDs of deleted rows count too, because an ID must never be used again.
    last = old.execute(
        "SELECT max((SELECT coalesce(max(id), 0) FROM " + table + "),"  # noqa: S608
        " coalesce((SELECT seq FROM sqlite_sequence WHERE name = ?), 0))",
        (table,),
    ).fetchone()[0]
    if last:
        db.execute("SELECT setval(pg_get_serial_sequence(%s, 'id'), %s)", (table, last))
