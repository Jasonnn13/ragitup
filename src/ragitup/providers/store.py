from ragitup.db import Connection, Row


def list_connections(db: Connection) -> list[Row]:
    return db.execute("SELECT * FROM provider ORDER BY lower(name)").fetchall()


def get_connection(db: Connection, connection_id: int) -> Row | None:
    row: Row | None = db.execute(
        "SELECT * FROM provider WHERE id = %s", (connection_id,)
    ).fetchone()
    return row


def add_connection(
    db: Connection, kind: str, name: str, base_url: str, api_key_encrypted: bytes | None
) -> None:
    with db.transaction():
        db.execute(
            "INSERT INTO provider (kind, name, base_url, api_key_encrypted)"
            " VALUES (%s, %s, %s, %s)",
            (kind, name, base_url, api_key_encrypted),
        )


def update_connection(
    db: Connection,
    connection_id: int,
    name: str,
    base_url: str,
    api_key_encrypted: bytes | None,
) -> None:
    with db.transaction():
        db.execute(
            "UPDATE provider SET name = %s, base_url = %s, api_key_encrypted = %s WHERE id = %s",
            (name, base_url, api_key_encrypted, connection_id),
        )


def delete_connection(db: Connection, connection_id: int) -> None:
    with db.transaction():
        db.execute("DELETE FROM provider WHERE id = %s", (connection_id,))


def list_uses(db: Connection, connection_id: int) -> list[str]:
    """Return what uses a model of this connection, as text for the page."""
    prefix = f"{connection_id}:%"
    uses = []
    if db.execute("SELECT 1 FROM default_model WHERE model LIKE %s", (prefix,)).fetchone():
        uses.append("the default models")
    bases = db.execute(
        "SELECT name FROM knowledge_base WHERE embedding_model LIKE %s ORDER BY name", (prefix,)
    )
    uses += [f"the knowledge base “{row['name']}”" for row in bases]
    assistants = db.execute(
        "SELECT name FROM assistant WHERE llm LIKE %s OR rerank_model LIKE %s ORDER BY name",
        (prefix, prefix),
    )
    return uses + [f"the assistant “{row['name']}”" for row in assistants]


def list_added_models(db: Connection) -> list[Row]:
    """Return the models that were entered by hand."""
    return db.execute(
        "SELECT provider_id, type, model FROM provider_model ORDER BY type, model"
    ).fetchall()


def add_model(db: Connection, connection_id: int, model_type: str, model: str) -> None:
    with db.transaction():
        db.execute(
            "INSERT INTO provider_model (provider_id, type, model) VALUES (%s, %s, %s)"
            " ON CONFLICT DO NOTHING",
            (connection_id, model_type, model),
        )


def remove_model(db: Connection, connection_id: int, model_type: str, model: str) -> None:
    with db.transaction():
        db.execute(
            "DELETE FROM provider_model WHERE provider_id = %s AND type = %s AND model = %s",
            (connection_id, model_type, model),
        )


def get_default_models(db: Connection) -> dict[str, str]:
    return {
        row["type"]: row["model"] for row in db.execute("SELECT type, model FROM default_model")
    }


def save_default_models(db: Connection, models: dict[str, str]) -> None:
    with db.transaction():
        db.execute("DELETE FROM default_model")
        db.cursor().executemany(
            "INSERT INTO default_model (type, model) VALUES (%s, %s)", list(models.items())
        )


def model_label(db: Connection, ref: str | None) -> str:
    """Return a model's name for a page, such as "openrouter/free (OpenRouter)"."""
    if not ref:
        return ""
    connection_id, _, model = ref.partition(":")
    row = db.execute("SELECT name FROM provider WHERE id::text = %s", (connection_id,)).fetchone()
    return f"{model} ({row['name'] if row else 'deleted connection'})"
