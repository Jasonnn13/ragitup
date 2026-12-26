import sqlite3
from dataclasses import dataclass

KEPT_RUNS = 50


@dataclass
class Changes:
    """What one sync did."""

    added: int = 0
    changed: int = 0
    removed: int = 0
    skipped: int = 0


def list_sources(db: sqlite3.Connection, knowledge_base_id: int) -> list[sqlite3.Row]:
    """Return the sources with their number of pages and the status of their last sync."""
    return db.execute(
        "SELECT source.*, (SELECT count(*) FROM document WHERE source_id = source.id) AS pages,"
        " (SELECT status FROM sync_run WHERE source_id = source.id ORDER BY id DESC LIMIT 1)"
        " AS last_status FROM source WHERE knowledge_base_id = ? ORDER BY name COLLATE NOCASE, id",
        (knowledge_base_id,),
    ).fetchall()


def get_source(db: sqlite3.Connection, source_id: int) -> sqlite3.Row | None:
    """Return a source with the name and embedding model of its knowledge base."""
    row: sqlite3.Row | None = db.execute(
        "SELECT source.*, knowledge_base.name AS knowledge_base_name, embedding_model"
        " FROM source JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        " WHERE source.id = ?",
        (source_id,),
    ).fetchone()
    return row


def add_source(
    db: sqlite3.Connection, knowledge_base_id: int, kind: str, settings: dict[str, object]
) -> int:
    with db:
        cursor = db.execute(
            "INSERT INTO source (knowledge_base_id, kind, name, address, scope, token_encrypted,"
            " interval_hours, auto_process, remove_deleted, next_sync_at)"
            " VALUES (:knowledge_base_id, :kind, :name, :address, :scope, :token_encrypted,"
            " :interval_hours, :auto_process, :remove_deleted, :next_sync_at)",
            {**settings, "knowledge_base_id": knowledge_base_id, "kind": kind},
        )
    assert cursor.lastrowid is not None  # noqa: S101
    return cursor.lastrowid


def update_source(db: sqlite3.Connection, source_id: int, settings: dict[str, object]) -> None:
    with db:
        db.execute(
            "UPDATE source SET name = :name, address = :address, scope = :scope,"
            " token_encrypted = :token_encrypted, interval_hours = :interval_hours,"
            " auto_process = :auto_process, remove_deleted = :remove_deleted,"
            " next_sync_at = :next_sync_at WHERE id = :id",
            {**settings, "id": source_id},
        )


def delete_source(db: sqlite3.Connection, source_id: int) -> list[int]:
    """Delete a source with its pages, and return their document IDs."""
    # One transaction, so a running sync cannot add a page in between.
    with db:
        rows = db.execute(
            "DELETE FROM document WHERE source_id = ? RETURNING id", (source_id,)
        ).fetchall()
        db.execute("DELETE FROM source WHERE id = ?", (source_id,))
    return [row["id"] for row in rows]


def request_sync(db: sqlite3.Connection, source_id: int, now: int) -> None:
    with db:
        db.execute("UPDATE source SET next_sync_at = ? WHERE id = ?", (now, source_id))


def start_next(db: sqlite3.Connection, now: int) -> tuple[sqlite3.Row, int] | None:
    """Begin the sync that has been due for longest. Return its source and the run's ID."""
    with db:
        # The next sync is planned now, so a request made during this one starts another.
        due = db.execute(
            "UPDATE source SET next_sync_at ="
            " CASE interval_hours WHEN 0 THEN NULL ELSE ? + interval_hours * 3600 END"
            " WHERE id = (SELECT id FROM source WHERE next_sync_at <= ?"
            " ORDER BY next_sync_at LIMIT 1) RETURNING id",
            (now, now),
        ).fetchone()
        if due is None:
            return None
        run_id = db.execute(
            "INSERT INTO sync_run (source_id, started_at) VALUES (?, ?)", (due["id"], now)
        ).lastrowid
    source = get_source(db, due["id"])
    if source is None or run_id is None:
        return None
    return source, run_id


def finish(
    db: sqlite3.Connection, run_id: int, status: str, changes: Changes, message: str
) -> None:
    with db:
        db.execute(
            "UPDATE sync_run SET status = ?, added = ?, changed = ?, removed = ?, skipped = ?,"
            " message = ? WHERE id = ?",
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
            "DELETE FROM sync_run WHERE source_id = (SELECT source_id FROM sync_run WHERE id = ?)"
            " AND id NOT IN (SELECT id FROM sync_run AS newer"
            " WHERE newer.source_id = sync_run.source_id ORDER BY id DESC LIMIT ?)",
            (run_id, KEPT_RUNS),
        )


def restart_interrupted(db: sqlite3.Connection, now: int) -> None:
    """Plan syncs again that were running when the app stopped."""
    with db:
        db.execute(
            "UPDATE source SET next_sync_at = ?"
            " WHERE id IN (SELECT source_id FROM sync_run WHERE status = 'running')",
            (now,),
        )
        db.execute(
            "UPDATE sync_run SET status = 'failed',"
            " message = 'The app was stopped during this sync, so it started again.'"
            " WHERE status = 'running'"
        )


def list_runs(db: sqlite3.Connection, source_id: int, limit: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT *, datetime(started_at, 'unixepoch') AS started FROM sync_run"
        " WHERE source_id = ? ORDER BY id DESC LIMIT ?",
        (source_id, limit),
    ).fetchall()
