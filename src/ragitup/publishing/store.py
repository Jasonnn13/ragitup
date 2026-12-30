import secrets
from collections.abc import Mapping

from psycopg.sql import SQL, Identifier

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
            " title = %(title)s, subtitle = %(subtitle)s, footer = %(footer)s,"
            " footer_link = %(footer_link)s, hide_picture = %(hide_picture)s,"
            " whole_answers = %(whole_answers)s, own_colors = %(own_colors)s,"
            " background = %(background)s, text_color = %(text_color)s,"
            " header_color = %(header_color)s, footer_color = %(footer_color)s,"
            " allowed_sites = %(allowed_sites)s, hourly_limit = %(hourly_limit)s"
            " WHERE assistant_id = %(assistant_id)s",
            {**values, "assistant_id": assistant_id},
        )


def set_published(db: Connection, assistant_id: int, published: bool) -> None:
    with db.transaction():
        _set_up(db, assistant_id)
        db.execute(
            "UPDATE publication SET published = %s WHERE assistant_id = %s",
            (published, assistant_id),
        )


def list_bots(db: Connection, channel: str) -> list[Row]:
    query = SQL(
        "SELECT assistant_id, token_encrypted, published FROM {}"
        " JOIN publication USING (assistant_id)"
    )
    return db.execute(query.format(_bots(channel))).fetchall()


def get_bot(db: Connection, channel: str, assistant_id: int) -> Row | None:
    query = SQL("SELECT * FROM {} WHERE assistant_id = %s").format(_bots(channel))
    row: Row | None = db.execute(query, (assistant_id,)).fetchone()
    return row


def save_choices(
    db: Connection, channel: str, assistant_id: int, choices: Mapping[str, bool]
) -> None:
    fields = SQL(", ").join(SQL("{} = %s").format(Identifier(name)) for name in choices)
    query = SQL("UPDATE {} SET {} WHERE assistant_id = %s").format(_bots(channel), fields)
    with db.transaction():
        db.execute(query, (*choices.values(), assistant_id))


def list_chats(db: Connection, assistant_id: int) -> list[Row]:
    """Return the people and groups that were chosen for a Telegram bot."""
    return db.execute(
        "SELECT * FROM telegram_chat WHERE assistant_id = %s ORDER BY lower(name), chat_id",
        (assistant_id,),
    ).fetchall()


def add_chat(db: Connection, assistant_id: int, chat_id: int, name: str) -> None:
    with db.transaction():
        db.execute(
            "INSERT INTO telegram_chat (assistant_id, chat_id, name) VALUES (%s, %s, %s)"
            " ON CONFLICT (assistant_id, chat_id) DO UPDATE SET name = excluded.name",
            (assistant_id, chat_id, name),
        )


def delete_chat(db: Connection, assistant_id: int, chat_id: int) -> None:
    with db.transaction():
        db.execute(
            "DELETE FROM telegram_chat WHERE assistant_id = %s AND chat_id = %s",
            (assistant_id, chat_id),
        )


def save_bot(db: Connection, channel: str, assistant_id: int, token_encrypted: bytes) -> None:
    with db.transaction():
        _set_up(db, assistant_id)
        query = SQL(
            "INSERT INTO {} (assistant_id, token_encrypted) VALUES (%s, %s)"
            " ON CONFLICT (assistant_id) DO UPDATE SET token_encrypted = excluded.token_encrypted"
        )
        db.execute(query.format(_bots(channel)), (assistant_id, token_encrypted))


def delete_bot(db: Connection, channel: str, assistant_id: int) -> None:
    query = SQL("DELETE FROM {} WHERE assistant_id = %s")
    with db.transaction():
        db.execute(query.format(_bots(channel)), (assistant_id,))


def _bots(channel: str) -> Identifier:
    return Identifier(f"{channel}_bot")


def _set_up(db: Connection, assistant_id: int) -> None:
    db.execute(
        "INSERT INTO publication (assistant_id, public_id) VALUES (%s, %s)"
        " ON CONFLICT (assistant_id) DO NOTHING",
        (assistant_id, secrets.token_urlsafe(16)),
    )
