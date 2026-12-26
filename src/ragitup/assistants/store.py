import secrets
import sqlite3
from collections.abc import Mapping

from ragitup.retrieval.search import Passage

Value = str | int | float | None


def list_assistants(db: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return all assistants with their knowledge, and how many answers were bad this week."""
    return db.execute(
        "SELECT assistant.id, name, avatar, description, coalesce(published, 0) AS published,"
        " (SELECT group_concat(knowledge_base.name, ', ') FROM knowledge_base"
        " JOIN assistant_knowledge_base ON knowledge_base_id = knowledge_base.id"
        " WHERE assistant_id = assistant.id) AS knowledge,"
        " count(*) FILTER (WHERE unanswered) AS unanswered,"
        " count(*) FILTER (WHERE rating = -1) AS disliked"
        " FROM assistant LEFT JOIN publication ON publication.assistant_id = assistant.id"
        " LEFT JOIN conversation ON conversation.assistant_id = assistant.id"
        " LEFT JOIN message ON conversation_id = conversation.id"
        " AND message.created_at > unixepoch() - 7 * 24 * 3600"
        " GROUP BY assistant.id ORDER BY name COLLATE NOCASE"
    ).fetchall()


def get_assistant(db: sqlite3.Connection, assistant_id: int) -> sqlite3.Row | None:
    """Return an assistant, with a flag that tells whether it is published."""
    row: sqlite3.Row | None = db.execute(
        "SELECT assistant.*, coalesce(published, 0) AS published FROM assistant"
        " LEFT JOIN publication ON assistant_id = assistant.id WHERE assistant.id = ?",
        (assistant_id,),
    ).fetchone()
    return row


def save_assistant(
    db: sqlite3.Connection,
    assistant_id: int | None,
    values: Mapping[str, Value],
    knowledge_base_ids: list[int],
) -> int:
    """Add an assistant, or change the one with this ID. The caller fixes the column names."""
    columns = ", ".join(values)
    marks = ", ".join(f":{name}" for name in values)
    with db:
        if assistant_id is None:
            cursor = db.execute(
                f"INSERT INTO assistant ({columns}) VALUES ({marks})",  # noqa: S608
                values,
            )
            assert cursor.lastrowid is not None  # noqa: S101
            assistant_id = cursor.lastrowid
        else:
            db.execute(
                f"UPDATE assistant SET ({columns}) = ({marks}) WHERE id = :id",  # noqa: S608
                {**values, "id": assistant_id},
            )
        db.execute("DELETE FROM assistant_knowledge_base WHERE assistant_id = ?", (assistant_id,))
        db.executemany(
            "INSERT INTO assistant_knowledge_base (assistant_id, knowledge_base_id) VALUES (?, ?)",
            [(assistant_id, base_id) for base_id in knowledge_base_ids],
        )
    return assistant_id


def delete_assistant(db: sqlite3.Connection, assistant_id: int) -> None:
    with db:
        db.execute("DELETE FROM assistant WHERE id = ?", (assistant_id,))


def assigned_knowledge(db: sqlite3.Connection, assistant_id: int) -> list[int]:
    rows = db.execute(
        "SELECT knowledge_base_id FROM assistant_knowledge_base WHERE assistant_id = ?",
        (assistant_id,),
    )
    return [row["knowledge_base_id"] for row in rows]


def list_questions(
    db: sqlite3.Connection,
    assistant_id: int,
    only_unanswered: bool,
    only_disliked: bool,
    limit: int,
    offset: int,
) -> tuple[list[sqlite3.Row], int]:
    """Return one page of questions, newest first, and how many there are in total."""
    source = (
        " FROM message JOIN conversation ON conversation.id = conversation_id"
        " WHERE assistant_id = ? AND unanswered >= ? AND rating <= ?"
    )
    filters = (assistant_id, only_unanswered, -1 if only_disliked else 1)
    total = db.execute("SELECT count(*)" + source, filters).fetchone()[0]
    rows = db.execute(
        "SELECT message.question, message.unanswered, rating, channel, token,"
        " datetime(message.created_at, 'unixepoch') AS asked"
        + source
        + " ORDER BY message.id DESC LIMIT ? OFFSET ?",
        (*filters, limit, offset),
    ).fetchall()
    return rows, total


def find_conversation(db: sqlite3.Connection, assistant_id: int, token: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM conversation WHERE token = ? AND assistant_id = ?", (token, assistant_id)
    ).fetchone()
    return row


def list_messages(db: sqlite3.Connection, conversation_id: int) -> list[sqlite3.Row]:
    """Return the messages of a conversation, each with its assistant's ID."""
    return db.execute(
        "SELECT message.*, assistant_id FROM message"
        " JOIN conversation ON conversation.id = conversation_id"
        " WHERE conversation_id = ? ORDER BY message.id",
        (conversation_id,),
    ).fetchall()


def find_message(db: sqlite3.Connection, assistant_id: int, message_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT message.* FROM message JOIN conversation ON conversation.id = conversation_id"
        " WHERE message.id = ? AND assistant_id = ?",
        (message_id, assistant_id),
    ).fetchone()
    return row


def list_citations(db: sqlite3.Connection, message_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM citation WHERE message_id = ? ORDER BY number", (message_id,)
    ).fetchall()


def add_message(
    db: sqlite3.Connection,
    assistant_id: int,
    channel: str,
    conversation_id: int | None,
    question: str,
    answer: str,
    unanswered: bool,
    sources: dict[int, Passage],
) -> int:
    """Save a question with its answer, in a new conversation if none is given."""
    with db:
        if conversation_id is None:
            conversation_id = db.execute(
                "INSERT INTO conversation (assistant_id, channel, token) VALUES (?, ?, ?)",
                (assistant_id, channel, secrets.token_urlsafe(16)),
            ).lastrowid
        message_id = db.execute(
            "INSERT INTO message (conversation_id, question, answer, unanswered)"
            " VALUES (?, ?, ?, ?)",
            (conversation_id, question, answer, unanswered),
        ).lastrowid
        # The passage may have been deleted while the answer was written.
        db.executemany(
            "INSERT INTO citation (message_id, number, chunk_id, document_name, text)"
            " VALUES (?, ?, (SELECT id FROM chunk WHERE id = ?), ?, ?)",
            [
                (message_id, number, source.chunk_id, source.document_name, source.text)
                for number, source in sources.items()
            ],
        )
    assert message_id is not None  # noqa: S101
    return message_id


def rate_message(
    db: sqlite3.Connection, conversation_id: int, message_id: int, rating: int
) -> bool:
    """Save what someone thinks of an answer. Return False if it is not in the conversation."""
    with db:
        cursor = db.execute(
            "UPDATE message SET rating = ? WHERE id = ? AND conversation_id = ?",
            (rating, message_id, conversation_id),
        )
    return cursor.rowcount == 1


def get_message(db: sqlite3.Connection, message_id: int) -> sqlite3.Row:
    """Return a message with its assistant's ID and the token of its conversation."""
    row: sqlite3.Row = db.execute(
        "SELECT message.*, assistant_id, token FROM message"
        " JOIN conversation ON conversation.id = conversation_id WHERE message.id = ?",
        (message_id,),
    ).fetchone()
    return row
