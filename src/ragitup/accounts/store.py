from ragitup.db import Connection, Row, single


def account_exists(db: Connection) -> bool:
    return db.execute("SELECT 1 FROM account").fetchone() is not None


def admin_exists(db: Connection) -> bool:
    """Tell whether someone can still sign in and manage the accounts."""
    query = "SELECT 1 FROM account WHERE is_admin AND NOT disabled AND password_hash IS NOT NULL"
    return db.execute(query).fetchone() is not None


def lock_accounts(db: Connection) -> None:
    """Keep other requests from changing accounts until the caller's transaction ends."""
    db.execute("LOCK TABLE account IN EXCLUSIVE MODE")


def add_first_account(db: Connection, username: str, password_hash: str) -> int | None:
    """Add an admin and return the ID, or None if there is an account already.

    The lock makes sure that two setup requests at the same moment cannot both succeed.
    """
    with db.transaction():
        lock_accounts(db)
        if account_exists(db):
            return None
        account_id: int = single(
            db,
            "INSERT INTO account (username, password_hash, is_admin) VALUES (%s, %s, TRUE)"
            " RETURNING id",
            (username, password_hash),
        )["id"]
    return account_id


def add_account(db: Connection, username: str, is_admin: bool) -> int | None:
    """Add an account without a password. Return its ID, or None if the name is taken."""
    row = db.execute(
        "INSERT INTO account (username, is_admin) VALUES (%s, %s)"
        " ON CONFLICT DO NOTHING RETURNING id",
        (username, is_admin),
    ).fetchone()
    return row["id"] if row else None


def list_accounts(db: Connection) -> list[Row]:
    return db.execute(
        "SELECT id, username, is_admin, disabled, password_hash IS NOT NULL AS joined"
        " FROM account ORDER BY lower(username)"
    ).fetchall()


def get_account(db: Connection, account_id: int) -> Row | None:
    row: Row | None = db.execute(
        "SELECT id, username, is_admin, disabled, password_hash IS NOT NULL AS joined"
        " FROM account WHERE id = %s",
        (account_id,),
    ).fetchone()
    return row


def find_account(db: Connection, username: str) -> Row | None:
    row: Row | None = db.execute(
        "SELECT id, password_hash, disabled FROM account WHERE lower(username) = lower(%s)",
        (username,),
    ).fetchone()
    return row


def set_admin(db: Connection, account_id: int, is_admin: bool) -> None:
    db.execute("UPDATE account SET is_admin = %s WHERE id = %s", (is_admin, account_id))


def set_disabled(db: Connection, account_id: int, disabled: bool) -> None:
    db.execute("UPDATE account SET disabled = %s WHERE id = %s", (disabled, account_id))


def set_password(db: Connection, account_id: int, password_hash: str) -> None:
    query = "UPDATE account SET password_hash = %s WHERE id = %s"
    db.execute(query, (password_hash, account_id))


def delete_account(db: Connection, account_id: int) -> None:
    db.execute("DELETE FROM account WHERE id = %s", (account_id,))


def save_link(db: Connection, account_id: int, token_hash: str, expires_at: int) -> None:
    """Replace the link of an account."""
    db.execute(
        "INSERT INTO account_link (account_id, token_hash, expires_at) VALUES (%s, %s, %s)"
        " ON CONFLICT (account_id) DO UPDATE"
        " SET token_hash = excluded.token_hash, expires_at = excluded.expires_at",
        (account_id, token_hash, expires_at),
    )


def find_link(db: Connection, token_hash: str, now: int) -> Row | None:
    """Return the account that a link is for, if the link still works."""
    row: Row | None = db.execute(
        "SELECT account.id, username FROM account_link JOIN account ON account.id = account_id"
        " WHERE token_hash = %s AND expires_at > %s AND NOT disabled",
        (token_hash, now),
    ).fetchone()
    return row


def delete_access(db: Connection, account_id: int) -> None:
    """Sign an account out everywhere, and end its link."""
    db.execute("DELETE FROM session WHERE account_id = %s", (account_id,))
    db.execute("DELETE FROM account_link WHERE account_id = %s", (account_id,))


def add_session(
    db: Connection, token_hash: str, account_id: int, now: int, expires_at: int
) -> None:
    with db.transaction():
        db.execute("DELETE FROM session WHERE expires_at <= %s", (now,))
        db.execute("INSERT INTO session VALUES (%s, %s, %s)", (token_hash, account_id, expires_at))


def session_account(db: Connection, token_hash: str, now: int) -> Row | None:
    row: Row | None = db.execute(
        "SELECT account.id, username, is_admin FROM session JOIN account ON account.id = account_id"
        " WHERE token_hash = %s AND expires_at > %s AND NOT disabled",
        (token_hash, now),
    ).fetchone()
    return row


def delete_session(db: Connection, token_hash: str) -> None:
    with db.transaction():
        db.execute("DELETE FROM session WHERE token_hash = %s", (token_hash,))
