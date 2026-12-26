import sqlite3


def enqueue(db: sqlite3.Connection, document_id: int) -> None:
    """Ask for a document to be processed. Runs in the caller's transaction."""
    # A job that has not started will pick up the newest settings, so a second is not needed.
    db.execute(
        "INSERT INTO job (document_id) SELECT ?"
        " WHERE NOT EXISTS (SELECT 1 FROM job WHERE document_id = ? AND attempts = 0)",
        (document_id, document_id),
    )
    db.execute(
        "UPDATE document SET status = 'waiting', error = NULL, outdated = 0 WHERE id = ?",
        (document_id,),
    )


def start_next(db: sqlite3.Connection, now: int) -> sqlite3.Row | None:
    """Return the oldest job that may run now, with this attempt counted."""
    with db:
        row: sqlite3.Row | None = db.execute(
            "UPDATE job SET attempts = attempts + 1"
            " WHERE id = (SELECT id FROM job WHERE run_after <= ? ORDER BY run_after, id LIMIT 1)"
            " RETURNING id, document_id, attempts",
            (now,),
        ).fetchone()
    return row


def finish(db: sqlite3.Connection, job_id: int) -> None:
    with db:
        db.execute("DELETE FROM job WHERE id = ?", (job_id,))


def postpone(db: sqlite3.Connection, job_id: int, run_after: int) -> None:
    with db:
        db.execute("UPDATE job SET run_after = ? WHERE id = ?", (run_after, job_id))


def forget_attempt(db: sqlite3.Connection, job_id: int) -> None:
    with db:
        db.execute("UPDATE job SET attempts = attempts - 1 WHERE id = ?", (job_id,))
