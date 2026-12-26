import sqlite3
from collections.abc import Mapping

from ragitup.retrieval.search import Passage

Value = str | int | float | None


def list_assistants(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT id, name, avatar, description FROM assistant ORDER BY name COLLATE NOCASE"
    ).fetchall()


def get_assistant(db: sqlite3.Connection, assistant_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM assistant WHERE id = ?", (assistant_id,)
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


def list_conversations(db: sqlite3.Connection, assistant_id: int) -> list[sqlite3.Row]:
    """Return conversations with their first question, newest first."""
    # shortcut: shows the newest 200, add pages when published assistants create more
    return db.execute(
        "SELECT conversation.id, datetime(conversation.created_at, 'unixepoch') AS started,"
        " count(message.id) AS questions, sum(unanswered) AS unanswered,"
        " (SELECT question FROM message WHERE conversation_id = conversation.id"
        " ORDER BY id LIMIT 1) AS title"
        " FROM conversation JOIN message ON conversation_id = conversation.id"
        " WHERE assistant_id = ? GROUP BY conversation.id ORDER BY conversation.id DESC LIMIT 200",
        (assistant_id,),
    ).fetchall()


def conversation_exists(db: sqlite3.Connection, assistant_id: int, conversation_id: int) -> bool:
    row = db.execute(
        "SELECT 1 FROM conversation WHERE id = ? AND assistant_id = ?",
        (conversation_id, assistant_id),
    ).fetchone()
    return row is not None


def list_messages(db: sqlite3.Connection, conversation_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM message WHERE conversation_id = ? ORDER BY id", (conversation_id,)
    ).fetchall()


def list_citations(db: sqlite3.Connection, message_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM citation WHERE message_id = ? ORDER BY number", (message_id,)
    ).fetchall()


def add_message(
    db: sqlite3.Connection,
    assistant_id: int,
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
                "INSERT INTO conversation (assistant_id) VALUES (?)", (assistant_id,)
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


def get_message(db: sqlite3.Connection, message_id: int) -> sqlite3.Row:
    row: sqlite3.Row = db.execute("SELECT * FROM message WHERE id = ?", (message_id,)).fetchone()
    return row
