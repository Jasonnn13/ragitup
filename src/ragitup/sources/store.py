from dataclasses import dataclass

from ragitup.db import Connection, Row, as_text, single

KEPT_RUNS = 50


@dataclass
class Changes:
    """What one sync did."""

    added: int = 0
    changed: int = 0
    removed: int = 0
    skipped: int = 0


def list_sources(db: Connection, knowledge_base_id: int) -> list[Row]:
    """Return the sources with their number of pages and the status of their last sync."""
    return db.execute(
        "SELECT source.*, (SELECT count(*) FROM document WHERE source_id = source.id) AS pages,"
        " (SELECT status FROM sync_run WHERE source_id = source.id ORDER BY id DESC LIMIT 1)"
        " AS last_status FROM source WHERE knowledge_base_id = %s ORDER BY lower(name), id",
        (knowledge_base_id,),
    ).fetchall()


def get_source(db: Connection, source_id: int) -> Row | None:
    """Return a source with the name and embedding model of its knowledge base."""
    row: Row | None = db.execute(
        "SELECT source.*, knowledge_base.name AS knowledge_base_name, embedding_model, owner_id,"
        " is_public"
        " FROM source JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        " WHERE source.id = %s",
        (source_id,),
    ).fetchone()
    return row


def add_source(
    db: Connection, knowledge_base_id: int, kind: str, settings: dict[str, object]
) -> int:
    with db.transaction():
        source_id: int = single(
            db,
            "INSERT INTO source (knowledge_base_id, kind, name, address, scope, token_encrypted,"
            " page_limit, account, interval_hours, auto_process, remove_deleted, next_sync_at)"
            " VALUES (%(knowledge_base_id)s, %(kind)s, %(name)s, %(address)s, %(scope)s,"
            " %(token_encrypted)s, %(page_limit)s, %(account)s, %(interval_hours)s,"
            " %(auto_process)s, %(remove_deleted)s, %(next_sync_at)s) RETURNING id",
            {**settings, "knowledge_base_id": knowledge_base_id, "kind": kind},
        )["id"]
    return source_id


def update_source(db: Connection, source_id: int, settings: dict[str, object]) -> None:
    with db.transaction():
        db.execute(
            "UPDATE source SET name = %(name)s, address = %(address)s, scope = %(scope)s,"
            " token_encrypted = %(token_encrypted)s, page_limit = %(page_limit)s,"
            " account = %(account)s,"
            " interval_hours = %(interval_hours)s,"
            " auto_process = %(auto_process)s, remove_deleted = %(remove_deleted)s,"
            " next_sync_at = %(next_sync_at)s WHERE id = %(id)s",
            {**settings, "id": source_id},
        )


def delete_source(db: Connection, source_id: int) -> list[int]:
    """Delete a source with its pages, and return their document IDs."""
    # One transaction, so a running sync cannot add a page in between.
    with db.transaction():
        rows = db.execute(
            "DELETE FROM document WHERE source_id = %s RETURNING id", (source_id,)
        ).fetchall()
        db.execute("DELETE FROM source WHERE id = %s", (source_id,))
    return [row["id"] for row in rows]


def request_sync(db: Connection, source_id: int, now: int) -> None:
    with db.transaction():
        db.execute("UPDATE source SET next_sync_at = %s WHERE id = %s", (now, source_id))


def start_next(db: Connection, now: int) -> tuple[Row, int] | None:
    """Begin the sync that has been due for longest. Return its source and the run's ID."""
    with db.transaction():
        # The next sync is planned now, so a request made during this one starts another.
        due = db.execute(
            "UPDATE source SET next_sync_at ="
            " CASE interval_hours WHEN 0 THEN NULL ELSE %s + interval_hours * 3600 END"
            " WHERE id = (SELECT id FROM source WHERE next_sync_at <= %s"
            " ORDER BY next_sync_at LIMIT 1) RETURNING id",
            (now, now),
        ).fetchone()
        if due is None:
            return None
        run_id = single(
            db,
            "INSERT INTO sync_run (source_id, started_at) VALUES (%s, %s) RETURNING id",
            (due["id"], now),
        )["id"]
    source = get_source(db, due["id"])
    if source is None:
        return None
    return source, run_id


def finish(db: Connection, run_id: int, status: str, changes: Changes, message: str) -> None:
    with db.transaction():
        db.execute(
            "UPDATE sync_run SET status = %s, added = %s, changed = %s, removed = %s, skipped = %s,"
            " message = %s WHERE id = %s",
            (
                status,
                changes.added,
                changes.changed,
                changes.removed,
                changes.skipped,
                message,
                run_id,
            ),
        )
        db.execute(
            "DELETE FROM sync_run WHERE source_id = (SELECT source_id FROM sync_run WHERE id = %s)"
            " AND id NOT IN (SELECT id FROM sync_run AS newer"
            " WHERE newer.source_id = sync_run.source_id ORDER BY id DESC LIMIT %s)",
            (run_id, KEPT_RUNS),
        )


def restart_interrupted(db: Connection, now: int) -> None:
    """Plan syncs again whose end was not saved, because the app or the database stopped."""
    with db.transaction():
        db.execute(
            "UPDATE source SET next_sync_at = %s"
            " WHERE id IN (SELECT source_id FROM sync_run WHERE status = 'running')",
            (now,),
        )
        db.execute(
            "UPDATE sync_run SET status = 'failed',"
            " message = 'This sync was interrupted, so it started again.'"
            " WHERE status = 'running'"
        )


def list_runs(db: Connection, source_id: int, limit: int) -> list[Row]:
    return db.execute(
        f"SELECT *, {as_text('started_at')} AS started FROM sync_run"  # noqa: S608
        " WHERE source_id = %s ORDER BY id DESC LIMIT %s",
        (source_id, limit),
    ).fetchall()
