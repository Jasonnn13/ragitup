import sqlite3


def get_provider(db: sqlite3.Connection) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT id, name, api_key_encrypted FROM provider"
    ).fetchone()
    return row


def save_provider(db: sqlite3.Connection, name: str, api_key_encrypted: bytes) -> None:
    # shortcut: one connection only, extend when a second provider is supported
    with db:
        db.execute(
            "INSERT INTO provider (id, name, api_key_encrypted) VALUES (1, ?, ?)"
            " ON CONFLICT (id) DO UPDATE SET"
            " name = excluded.name, api_key_encrypted = excluded.api_key_encrypted",
            (name, api_key_encrypted),
        )


def get_default_models(db: sqlite3.Connection) -> dict[str, str]:
    return {
        row["type"]: row["model"] for row in db.execute("SELECT type, model FROM default_model")
    }


def save_default_models(db: sqlite3.Connection, provider_id: int, models: dict[str, str]) -> None:
    with db:
        db.execute("DELETE FROM default_model")
        db.executemany(
            "INSERT INTO default_model (type, provider_id, model) VALUES (?, ?, ?)",
            [(model_type, provider_id, model) for model_type, model in models.items()],
        )
