import sqlite3


def account_exists(db: sqlite3.Connection) -> bool:
    return db.execute("SELECT 1 FROM account").fetchone() is not None


def add_first_account(db: sqlite3.Connection, username: str, password_hash: str) -> int | None:
    """Add the account and return its ID, or None if there is one already.

    One statement does both, so two setup requests cannot both succeed.
    """
    with db:
        cursor = db.execute(
            "INSERT INTO account (username, password_hash)"
            " SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM account)",
            (username, password_hash),
        )
    return cursor.lastrowid if cursor.rowcount == 1 else None


def find_account(db: sqlite3.Connection, username: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT id, password_hash FROM account WHERE username = ?", (username,)
    ).fetchone()
    return row


def add_session(
    db: sqlite3.Connection, token_hash: str, account_id: int, now: int, expires_at: int
) -> None:
    with db:
        db.execute("DELETE FROM session WHERE expires_at <= ?", (now,))
        db.execute("INSERT INTO session VALUES (?, ?, ?)", (token_hash, account_id, expires_at))


def session_username(db: sqlite3.Connection, token_hash: str, now: int) -> str | None:
    row = db.execute(
        "SELECT username FROM session JOIN account ON account.id = account_id"
        " WHERE token_hash = ? AND expires_at > ?",
        (token_hash, now),
    ).fetchone()
    return row["username"] if row else None


def delete_session(db: sqlite3.Connection, token_hash: str) -> None:
    with db:
        db.execute("DELETE FROM session WHERE token_hash = ?", (token_hash,))
