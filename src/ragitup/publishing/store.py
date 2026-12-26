import secrets
import sqlite3
from collections.abc import Mapping


def get_publication(db: sqlite3.Connection, assistant_id: int) -> sqlite3.Row:
    """Return how an assistant is published. New assistants are unpublished."""
    with db:
        _set_up(db, assistant_id)
    row: sqlite3.Row = db.execute(
        "SELECT * FROM publication WHERE assistant_id = ?", (assistant_id,)
    ).fetchone()
    return row


def find_published(db: sqlite3.Connection, public_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM publication WHERE public_id = ? AND published", (public_id,)
    ).fetchone()
    return row


def save_look(db: sqlite3.Connection, assistant_id: int, values: Mapping[str, str | int]) -> None:
    with db:
        _set_up(db, assistant_id)
        db.execute(
            "UPDATE publication SET color = :color, theme = :theme, position = :position,"
            " subtitle = :subtitle, footer = :footer, allowed_sites = :allowed_sites,"
            " hourly_limit = :hourly_limit WHERE assistant_id = :assistant_id",
            {**values, "assistant_id": assistant_id},
        )


def set_published(db: sqlite3.Connection, assistant_id: int, published: bool) -> None:
    with db:
        _set_up(db, assistant_id)
        db.execute(
            "UPDATE publication SET published = ? WHERE assistant_id = ?", (published, assistant_id)
        )


def list_bots(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT assistant_id, token_encrypted, published FROM discord_bot"
        " JOIN publication USING (assistant_id)"
    ).fetchall()


def save_bot(db: sqlite3.Connection, assistant_id: int, token_encrypted: bytes) -> None:
    with db:
        _set_up(db, assistant_id)
        db.execute(
            "INSERT INTO discord_bot (assistant_id, token_encrypted) VALUES (?, ?)"
            " ON CONFLICT (assistant_id) DO UPDATE SET token_encrypted = excluded.token_encrypted",
            (assistant_id, token_encrypted),
        )


def delete_bot(db: sqlite3.Connection, assistant_id: int) -> None:
    with db:
        db.execute("DELETE FROM discord_bot WHERE assistant_id = ?", (assistant_id,))


def _set_up(db: sqlite3.Connection, assistant_id: int) -> None:
    db.execute(
        "INSERT INTO publication (assistant_id, public_id) VALUES (?, ?)"
        " ON CONFLICT (assistant_id) DO NOTHING",
        (assistant_id, secrets.token_urlsafe(16)),
    )
