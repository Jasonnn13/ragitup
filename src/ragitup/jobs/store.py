from ragitup.db import Connection, Row


def enqueue(db: Connection, document_id: int) -> None:
    """Ask for a document to be processed. Runs in the caller's transaction."""
    # The document comes before its job, as when it is deleted. Else both can wait for each other.
    known = db.execute(
        "UPDATE document SET status = 'waiting', error = NULL, outdated = false WHERE id = %s",
        (document_id,),
    )
    if known.rowcount == 0:
        return  # It was deleted in the meantime.
    # A job that has not started will pick up the newest settings, so a second is not needed.
    # The update keeps the worker from starting that job before the caller's changes are saved.
    waiting = db.execute(
        "UPDATE job SET attempts = 0 WHERE document_id = %s AND attempts = 0", (document_id,)
    )
    if waiting.rowcount == 0:
        db.execute("INSERT INTO job (document_id) VALUES (%s)", (document_id,))


def start_next(db: Connection, now: int) -> Row | None:
    """Return the oldest job that may run now, with this attempt counted."""
    with db.transaction():
        row: Row | None = db.execute(
            "UPDATE job SET attempts = attempts + 1"
            " WHERE id = (SELECT id FROM job WHERE run_after <= %s ORDER BY run_after, id LIMIT 1)"
            " RETURNING id, document_id, attempts",
            (now,),
        ).fetchone()
    return row


def finish(db: Connection, job_id: int) -> None:
    with db.transaction():
        db.execute("DELETE FROM job WHERE id = %s", (job_id,))


def postpone(db: Connection, job_id: int, run_after: int) -> None:
    with db.transaction():
        db.execute("UPDATE job SET run_after = %s WHERE id = %s", (run_after, job_id))


def forget_attempt(db: Connection, job_id: int) -> None:
    with db.transaction():
        db.execute("UPDATE job SET attempts = attempts - 1 WHERE id = %s", (job_id,))
