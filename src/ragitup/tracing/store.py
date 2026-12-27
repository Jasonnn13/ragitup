from ragitup.db import Connection, Row


def get_settings(db: Connection) -> Row | None:
    row: Row | None = db.execute("SELECT * FROM langfuse").fetchone()
    return row


def save_settings(db: Connection, host: str, public_key: str, secret_key_encrypted: bytes) -> None:
    with db.transaction():
        db.execute(
            "INSERT INTO langfuse (id, host, public_key, secret_key_encrypted)"
            " VALUES (1, %s, %s, %s) ON CONFLICT (id) DO UPDATE SET host = excluded.host,"
            " public_key = excluded.public_key,"
            " secret_key_encrypted = excluded.secret_key_encrypted",
            (host, public_key, secret_key_encrypted),
        )


def delete_settings(db: Connection) -> None:
    with db.transaction():
        db.execute("DELETE FROM langfuse")
