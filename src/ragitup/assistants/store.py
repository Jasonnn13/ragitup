import secrets
from collections.abc import Mapping, Sequence

from ragitup.assistants.answering import Answer
from ragitup.assistants.attachments import AttachedFile
from ragitup.db import Connection, Row, as_text, generation, single
from ragitup.explaining.store import save_searches
from ragitup.forms import FormError
from ragitup.providers.client import ProviderError
from ragitup.providers.store import get_default_models
from ragitup.sharing import VISIBLE

Value = str | int | float | None

# The names of the files that were attached to a question, and how often it was searched for.
_FILES_AND_SEARCHES = (
    "ARRAY(SELECT name FROM attached_file WHERE message_id = message.id ORDER BY attached_file.id)"
    " AS files, (SELECT count(*) FROM answer_search WHERE message_id = message.id) AS searches"
)


def list_assistants(db: Connection, account_id: int) -> list[Row]:
    """Return what this person can open, and how many answers were bad this week."""
    return db.execute(
        "SELECT assistant.id, name, avatar, description, is_public, owner_id, username AS owner,"  # noqa: S608
        " coalesce(published, false) AS published,"
        " (SELECT string_agg(knowledge_base.name, ', ' ORDER BY lower(knowledge_base.name))"
        " FROM knowledge_base"
        " JOIN assistant_knowledge ON knowledge_base_id = knowledge_base.id"
        " WHERE assistant_id = assistant.id) AS knowledge,"
        " count(*) FILTER (WHERE unanswered) AS unanswered,"
        " count(*) FILTER (WHERE rating = -1) AS disliked"
        " FROM assistant JOIN account ON account.id = owner_id"
        " LEFT JOIN publication ON publication.assistant_id = assistant.id"
        " LEFT JOIN conversation ON conversation.assistant_id = assistant.id"
        " LEFT JOIN message ON conversation_id = conversation.id"
        " AND message.created_at > extract(epoch FROM now()) - 7 * 24 * 3600"
        f" WHERE {VISIBLE.format('assistant')}"
        " GROUP BY assistant.id, username, published ORDER BY lower(name), id",
        {"account": account_id},
    ).fetchall()


def get_assistant(db: Connection, assistant_id: int) -> Row | None:
    """Return an assistant with its owner's name, whether it is published and what it can use."""
    row: Row | None = db.execute(
        "SELECT assistant.*, assistant.xmin::text AS version, username AS owner,"
        " coalesce(published, false) AS published,"
        " allow_web AND EXISTS (SELECT 1 FROM tavily) AS searches_web,"
        " allow_files AND (picture_model <> ''"
        " OR EXISTS (SELECT 1 FROM default_model WHERE type = 'picture')) AS reads_pictures"
        " FROM assistant JOIN account ON account.id = owner_id"
        " LEFT JOIN publication ON assistant_id = assistant.id WHERE assistant.id = %s",
        (assistant_id,),
    ).fetchone()
    return row


def save_assistant(
    db: Connection,
    assistant_id: int | None,
    values: Mapping[str, Value],
    knowledge_base_ids: list[int],
    version: str = "",
) -> int | None:
    """Add an assistant, or change the one with this ID. The caller fixes the column names.

    Return its ID, or None if it no longer has the given version. An empty one always fits.
    """
    columns = ", ".join(values)
    marks = ", ".join(f"%({name})s" for name in values)
    with db.transaction():
        if assistant_id is None:
            assistant_id = single(
                db,
                f"INSERT INTO assistant ({columns}) VALUES ({marks}) RETURNING id",  # noqa: S608
                values,
            )["id"]
        else:
            saved = db.execute(
                f"UPDATE assistant SET ({columns}) = ({marks}) WHERE id = %(id)s"  # noqa: S608
                " AND %(version)s IN ('', xmin::text)",
                {**values, "id": assistant_id, "version": version},
            )
            if not saved.rowcount:
                return None
        db.execute("DELETE FROM assistant_knowledge_base WHERE assistant_id = %s", (assistant_id,))
        db.cursor().executemany(
            "INSERT INTO assistant_knowledge_base (assistant_id, knowledge_base_id)"
            " VALUES (%s, %s)",
            [(assistant_id, base_id) for base_id in knowledge_base_ids],
        )
    assert assistant_id is not None  # noqa: S101
    return assistant_id


def delete_assistant(db: Connection, assistant_id: int) -> None:
    with db.transaction():
        db.execute("DELETE FROM assistant WHERE id = %s", (assistant_id,))


def set_model(db: Connection, assistant_id: int, model: str) -> None:
    with db.transaction():
        db.execute("UPDATE assistant SET llm = %s WHERE id = %s", (model, assistant_id))


def assigned_knowledge(db: Connection, assistant_id: int) -> list[int]:
    rows = db.execute(
        "SELECT knowledge_base_id FROM assistant_knowledge WHERE assistant_id = %s",
        (assistant_id,),
    )
    return [row["knowledge_base_id"] for row in rows]


def list_questions(
    db: Connection,
    assistant_id: int,
    only_unanswered: bool,
    only_disliked: bool,
    limit: int,
    offset: int,
) -> tuple[list[Row], int]:
    """Return one page of questions, newest first, and how many there are in total."""
    source = (
        " FROM message JOIN conversation ON conversation.id = conversation_id"
        " WHERE assistant_id = %s AND unanswered >= %s AND rating <= %s"
    )
    filters = (assistant_id, only_unanswered, -1 if only_disliked else 1)
    total = single(db, "SELECT count(*) AS total" + source, filters)["total"]
    rows = db.execute(
        "SELECT message.question, message.unanswered, rating, channel, token, visitor,"
        f" {as_text('message.created_at')} AS asked"
        + source
        + " ORDER BY message.id DESC LIMIT %s OFFSET %s",
        (*filters, limit, offset),
    ).fetchall()
    return rows, total


def find_conversation(db: Connection, assistant_id: int, token: str) -> Row | None:
    row: Row | None = db.execute(
        "SELECT * FROM conversation WHERE token = %s AND assistant_id = %s", (token, assistant_id)
    ).fetchone()
    return row


def delete_conversation(db: Connection, conversation_id: int) -> None:
    with db.transaction():
        db.execute("DELETE FROM conversation WHERE id = %s", (conversation_id,))


def delete_all_conversations(db: Connection, assistant_id: int) -> None:
    with db.transaction():
        db.execute("DELETE FROM conversation WHERE assistant_id = %s", (assistant_id,))


def set_keep_days(db: Connection, assistant_id: int, days: int) -> None:
    with db.transaction():
        db.execute("UPDATE assistant SET keep_days = %s WHERE id = %s", (days, assistant_id))


def delete_old_conversations(db: Connection, now: int) -> None:
    """Delete conversations whose last question is older than their assistant keeps them."""
    with db.transaction():
        db.execute(
            "DELETE FROM conversation USING assistant"
            " WHERE assistant.id = assistant_id AND keep_days > 0 AND NOT EXISTS"
            " (SELECT 1 FROM message WHERE conversation_id = conversation.id"
            " AND message.created_at > %s - keep_days * 86400)",
            (now,),
        )


def list_messages(db: Connection, conversation_id: int) -> list[Row]:
    """Return the messages of a conversation, each with its assistant's ID."""
    return db.execute(
        f"SELECT message.*, assistant_id, {_FILES_AND_SEARCHES} FROM message"  # noqa: S608
        " JOIN conversation ON conversation.id = conversation_id"
        " WHERE conversation_id = %s ORDER BY message.id",
        (conversation_id,),
    ).fetchall()


def find_message(db: Connection, assistant_id: int, message_id: int) -> Row | None:
    row: Row | None = db.execute(
        f"SELECT message.*, token, {_FILES_AND_SEARCHES} FROM message"  # noqa: S608
        " JOIN conversation ON conversation.id = conversation_id"
        " WHERE message.id = %s AND assistant_id = %s",
        (message_id, assistant_id),
    ).fetchone()
    return row


def list_citations(db: Connection, message_id: int) -> list[Row]:
    return db.execute(
        "SELECT * FROM citation WHERE message_id = %s ORDER BY number", (message_id,)
    ).fetchall()


def list_attached_files(db: Connection, conversation_id: int) -> list[AttachedFile]:
    rows = db.execute(
        "SELECT attached_file.* FROM attached_file JOIN message ON message.id = message_id"
        " WHERE conversation_id = %s ORDER BY attached_file.id",
        (conversation_id,),
    )
    return [
        AttachedFile(
            row["name"],
            row["passages"],
            id=row["id"],
            embedding_model=row["embedding_model"],
            vectors=row["vectors"],
        )
        for row in rows
    ]


def embedding_model(db: Connection, knowledge_base_ids: list[int]) -> str:
    """Return the embedding model for attached files: that of the knowledge, or the default."""
    row = db.execute(
        "SELECT embedding_model FROM knowledge_base WHERE id = ANY(%s) ORDER BY id LIMIT 1",
        (knowledge_base_ids,),
    ).fetchone()
    model: str = row["embedding_model"] if row else get_default_models(db).get("embedding", "")
    if not model:
        raise ProviderError("Choose the default models first, on the Models page.")
    return model


def check_generation(db: Connection, started: int) -> None:
    if generation(db) != started:
        raise FormError("A backup was restored just now. Open this page again and ask again.")


def add_message(
    db: Connection,
    started: int,
    assistant_id: int,
    channel: str,
    conversation_id: int | None,
    question: str,
    answer: Answer,
    visitor: str = "",
    files: Sequence[AttachedFile] = (),
    newly_long: Sequence[AttachedFile] = (),
) -> int:
    """Save a question with its files and answer, in a new conversation if none is given.

    Started is the generation of the data when the question was asked. Newly long are earlier
    files of the conversation that got vectors for this question.
    """
    with db.transaction():
        # A restore needs this table for itself, so none can happen after the check.
        db.execute("LOCK TABLE message IN ROW EXCLUSIVE MODE")
        check_generation(db, started)
        if conversation_id is None:
            conversation_id = single(
                db,
                "INSERT INTO conversation (assistant_id, channel, token, visitor)"
                " VALUES (%s, %s, %s, %s) RETURNING id",
                (assistant_id, channel, secrets.token_urlsafe(16), visitor),
            )["id"]
        message_id: int = single(
            db,
            "INSERT INTO message"
            " (conversation_id, question, answer, unanswered, web_question, files_in_part)"
            " VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (
                conversation_id,
                question,
                answer.text,
                answer.unanswered,
                answer.web_question,
                answer.files_in_part,
            ),
        )["id"]
        db.cursor().executemany(
            "INSERT INTO attached_file (message_id, name, passages, embedding_model, vectors)"
            " VALUES (%s, %s, %s, %s, %s)",
            [
                (message_id, file.name, file.passages, file.embedding_model, file.vectors)
                for file in files
            ],
        )
        db.cursor().executemany(
            "UPDATE attached_file SET embedding_model = %s, vectors = %s WHERE id = %s",
            [(file.embedding_model, file.vectors, file.id) for file in newly_long],
        )
        # The passage may have been deleted while the answer was written.
        db.cursor().executemany(
            "INSERT INTO citation"
            " (message_id, number, chunk_id, attached, url, document_name, text)"
            " VALUES (%s, %s, (SELECT id FROM chunk WHERE id = %s), %s, %s, %s, %s)",
            [
                (
                    message_id,
                    number,
                    source.chunk_id,
                    source.chunk_id is None and not source.url,
                    source.url,
                    source.document_name,
                    source.text,
                )
                for number, source in answer.sources.items()
            ],
        )
        save_searches(db, answer.searches, message_id=message_id)
    return message_id


def rate_message(db: Connection, conversation_id: int, message_id: int, rating: int) -> bool:
    """Save what someone thinks of an answer. Return False if it is not in the conversation."""
    with db.transaction():
        cursor = db.execute(
            "UPDATE message SET rating = %s WHERE id = %s AND conversation_id = %s",
            (rating, message_id, conversation_id),
        )
    return cursor.rowcount == 1


def get_message(db: Connection, message_id: int) -> Row:
    """Return a message with its assistant's ID and the token of its conversation."""
    return single(
        db,
        f"SELECT message.*, assistant_id, token, {_FILES_AND_SEARCHES} FROM message"  # noqa: S608
        " JOIN conversation ON conversation.id = conversation_id WHERE message.id = %s",
        (message_id,),
    )
