import secrets
from collections.abc import Mapping

from ragitup.db import Connection, Row, single


def get_publication(db: Connection, assistant_id: int) -> Row:
    """Return how an assistant is published. New assistants are unpublished."""
    with db.transaction():
        _set_up(db, assistant_id)
    return single(db, "SELECT * FROM publication WHERE assistant_id = %s", (assistant_id,))


def find_published(db: Connection, public_id: str) -> Row | None:
    row: Row | None = db.execute(
        "SELECT * FROM publication WHERE public_id = %s AND published", (public_id,)
    ).fetchone()
    return row


def save_look(db: Connection, assistant_id: int, values: Mapping[str, str | int]) -> None:
    with db.transaction():
        _set_up(db, assistant_id)
        db.execute(
            "UPDATE publication SET color = %(color)s, theme = %(theme)s, position = %(position)s,"
            " subtitle = %(subtitle)s, footer = %(footer)s, allowed_sites = %(allowed_sites)s,"
            " hourly_limit = %(hourly_limit)s WHERE assistant_id = %(assistant_id)s",
            {**values, "assistant_id": assistant_id},
        )


def set_published(db: Connection, assistant_id: int, published: bool) -> None:
    with db.transaction():
        _set_up(db, assistant_id)
        db.execute(
            "UPDATE publication SET published = %s WHERE assistant_id = %s",
            (published, assistant_id),
        )


def list_bots(db: Connection) -> list[Row]:
    return db.execute(
        "SELECT assistant_id, token_encrypted, published FROM discord_bot"
        " JOIN publication USING (assistant_id)"
    ).fetchall()


def save_bot(db: Connection, assistant_id: int, token_encrypted: bytes) -> None:
    with db.transaction():
        _set_up(db, assistant_id)
        db.execute(
            "INSERT INTO discord_bot (assistant_id, token_encrypted) VALUES (%s, %s)"
            " ON CONFLICT (assistant_id) DO UPDATE SET token_encrypted = excluded.token_encrypted",
            (assistant_id, token_encrypted),
        )


def delete_bot(db: Connection, assistant_id: int) -> None:
    with db.transaction():
        db.execute("DELETE FROM discord_bot WHERE assistant_id = %s", (assistant_id,))


def _set_up(db: Connection, assistant_id: int) -> None:
    db.execute(
        "INSERT INTO publication (assistant_id, public_id) VALUES (%s, %s)"
        " ON CONFLICT (assistant_id) DO NOTHING",
        (assistant_id, secrets.token_urlsafe(16)),
    )
