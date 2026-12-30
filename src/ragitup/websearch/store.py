from ragitup.db import Connection


def get_key(db: Connection) -> bytes | None:
    """Return the encrypted API key, or None if Tavily is not connected."""
    row = db.execute("SELECT api_key_encrypted FROM tavily").fetchone()
    return row["api_key_encrypted"] if row else None


def save_key(db: Connection, api_key_encrypted: bytes) -> None:
    with db.transaction():
        db.execute(
            "INSERT INTO tavily (id, api_key_encrypted) VALUES (1, %s)"
            " ON CONFLICT (id) DO UPDATE SET api_key_encrypted = excluded.api_key_encrypted",
            (api_key_encrypted,),
        )


def delete_key(db: Connection) -> None:
    with db.transaction():
        db.execute("DELETE FROM tavily")
