from ragitup.db import Connection, Row, single


def account_exists(db: Connection) -> bool:
    return db.execute("SELECT 1 FROM account").fetchone() is not None


def add_first_account(db: Connection, username: str, password_hash: str) -> int | None:
    """Add the account and return its ID, or None if there is one already.

    The lock makes sure that two setup requests at the same moment cannot both succeed.
    """
    with db.transaction():
        db.execute("LOCK TABLE account IN EXCLUSIVE MODE")
        if account_exists(db):
            return None
        account_id: int = single(
            db,
            "INSERT INTO account (username, password_hash) VALUES (%s, %s) RETURNING id",
            (username, password_hash),
        )["id"]
    return account_id


def find_account(db: Connection, username: str) -> Row | None:
    row: Row | None = db.execute(
        "SELECT id, password_hash FROM account WHERE lower(username) = lower(%s)", (username,)
    ).fetchone()
    return row


def add_session(
    db: Connection, token_hash: str, account_id: int, now: int, expires_at: int
) -> None:
    with db.transaction():
        db.execute("DELETE FROM session WHERE expires_at <= %s", (now,))
        db.execute("INSERT INTO session VALUES (%s, %s, %s)", (token_hash, account_id, expires_at))


def session_username(db: Connection, token_hash: str, now: int) -> str | None:
    row = db.execute(
        "SELECT username FROM session JOIN account ON account.id = account_id"
        " WHERE token_hash = %s AND expires_at > %s",
        (token_hash, now),
    ).fetchone()
    return row["username"] if row else None


def delete_session(db: Connection, token_hash: str) -> None:
    with db.transaction():
        db.execute("DELETE FROM session WHERE token_hash = %s", (token_hash,))
