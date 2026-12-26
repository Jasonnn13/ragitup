import sqlite3


def get_settings(db: sqlite3.Connection) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute("SELECT * FROM langfuse").fetchone()
    return row


def save_settings(
    db: sqlite3.Connection, host: str, public_key: str, secret_key_encrypted: bytes
) -> None:
    with db:
        db.execute(
            "INSERT OR REPLACE INTO langfuse (id, host, public_key, secret_key_encrypted)"
            " VALUES (1, ?, ?, ?)",
            (host, public_key, secret_key_encrypted),
        )


def delete_settings(db: sqlite3.Connection) -> None:
    with db:
        db.execute("DELETE FROM langfuse")
