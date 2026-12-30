from collections.abc import Sequence

from psycopg.types.json import Jsonb

from ragitup.db import Connection, Row
from ragitup.retrieval.search import Search
from ragitup.sharing import VISIBLE


def save_searches(
    db: Connection,
    searches: Sequence[Search],
    message_id: int | None = None,
    result_id: int | None = None,
) -> None:
    """Keep what an answer was based on, in the caller's transaction."""
    db.cursor().executemany(
        "INSERT INTO answer_search (message_id, result_id, position, question, threshold,"
        " candidates, top_n, newest_revision, compared, left_out, file_filter, filter_missing)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        [
            (
                message_id,
                result_id,
                position,
                search.question,
                search.settings.threshold,
                search.settings.candidates,
                search.settings.top_n,
                search.newest_revision,
                Jsonb(
                    [
                        (item.point_id, item.score, item.keyword_score, item.meaning_score)
                        for item in search.compared
                    ]
                ),
                Jsonb(sorted(search.left_out)),
                search.settings.files.text,
                search.settings.files.missing,
            )
            for position, search in enumerate(searches, 1)
        ],
    )


def list_message_searches(db: Connection, message_id: int) -> list[Row]:
    return db.execute(
        "SELECT * FROM answer_search WHERE message_id = %s ORDER BY position", (message_id,)
    ).fetchall()


def list_result_searches(db: Connection, result_id: int) -> list[Row]:
    return db.execute(
        "SELECT * FROM answer_search WHERE result_id = %s ORDER BY position", (result_id,)
    ).fetchall()


def find_similar(
    db: Connection,
    account_id: int,
    assistant_id: int,
    expected: list[str],
    question: list[str],
    document_name: str,
    limit: int,
) -> list[Row]:
    """Return passages that this person can open and that contain most of the expected words.

    Passages of the named file come first. The question's words decide between equal ones.
    """
    # shortcut: reads every passage, which takes 4 to 10 seconds for 100,000. Add a word index then.
    return db.execute(
        "SELECT chunk.id, chunk.text, point_id, chunk.enabled, revision, document_id,"  # noqa: S608
        " knowledge_base_id, document.enabled AS file_enabled, document.name AS document_name,"
        " knowledge_base.name AS knowledge_base_name,"
        " EXISTS (SELECT 1 FROM assistant_knowledge AS assigned"
        " WHERE assigned.assistant_id = %(assistant)s"
        " AND assigned.knowledge_base_id = document.knowledge_base_id) AS assigned"
        " FROM chunk JOIN document ON document.id = document_id"
        " JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        # OFFSET 0 keeps PostgreSQL from changing the text to small letters for each word again.
        " CROSS JOIN LATERAL (SELECT lower(chunk.text) AS text OFFSET 0) AS small"
        " CROSS JOIN LATERAL (SELECT count(*) AS words FROM unnest(%(expected)s::text[]) AS word"
        " WHERE strpos(small.text, word) > 0) AS expected"
        " CROSS JOIN LATERAL (SELECT count(*) AS words FROM unnest(%(question)s::text[]) AS word"
        " WHERE strpos(small.text, word) > 0) AS asked"
        f" WHERE expected.words > 0 AND {VISIBLE.format('knowledge_base')}"
        " ORDER BY document.name = %(name)s DESC, expected.words DESC, asked.words DESC, chunk.id"
        " LIMIT %(limit)s",
        {
            "account": account_id,
            "assistant": assistant_id,
            "expected": expected,
            "question": question,
            "name": document_name,
            "limit": limit,
        },
    ).fetchall()


def list_unread_files(db: Connection, assistant_id: int, limit: int) -> list[Row]:
    """Return files the assistant may use whose text is not, or not completely, searchable."""
    return db.execute(
        "SELECT document.id, name, status, error FROM document"
        " JOIN assistant_knowledge USING (knowledge_base_id)"
        " WHERE assistant_id = %s AND (status <> 'ready' OR outdated)"
        " ORDER BY document.id DESC LIMIT %s",
        (assistant_id, limit),
    ).fetchall()
