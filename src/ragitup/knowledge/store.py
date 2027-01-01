from collections.abc import Sequence
from dataclasses import astuple, dataclass, field
from typing import Any

from psycopg.types.json import Jsonb

from ragitup.db import Connection, Row, single
from ragitup.sharing import VISIBLE

_UNUSED = (
    "NOT EXISTS (SELECT 1 FROM document WHERE knowledge_base_id = knowledge_base.id"
    " AND (id IN (SELECT document_id FROM chunk) OR id IN (SELECT document_id FROM job)))"
)


def list_knowledge_bases(db: Connection, account_id: int) -> list[Row]:
    """Return what this person can open, with the number of files and how many of those failed."""
    return db.execute(
        "SELECT knowledge_base.id, knowledge_base.name, avatar, description, is_public, owner_id,"  # noqa: S608
        " username AS owner, count(document.id) AS files,"
        " count(*) FILTER (WHERE status = 'failed') AS failed"
        " FROM knowledge_base JOIN account ON account.id = owner_id"
        " LEFT JOIN document ON knowledge_base_id = knowledge_base.id"
        f" WHERE {VISIBLE.format('knowledge_base')}"
        " GROUP BY knowledge_base.id, username ORDER BY lower(knowledge_base.name), id",
        {"account": account_id},
    ).fetchall()


def get_knowledge_base(db: Connection, knowledge_base_id: int) -> Row | None:
    """Return a knowledge base with the name of its owner."""
    return _one(
        db,
        "SELECT knowledge_base.*, knowledge_base.xmin::text AS version, username AS owner"
        " FROM knowledge_base JOIN account ON account.id = owner_id WHERE knowledge_base.id = %s",
        (knowledge_base_id,),
    )


def add_knowledge_base(
    db: Connection,
    owner_id: int,
    name: str,
    embedding_model: str,
    parser: str = "general",
    combine_sections: bool = True,
    is_public: bool = False,
) -> int:
    with db.transaction():
        knowledge_base_id: int = single(
            db,
            "INSERT INTO knowledge_base"
            " (owner_id, is_public, name, embedding_model, parser, combine_sections, pdf_reader,"
            " skip_page_edges, skip_contents, tables_apart, name_weight)"
            " VALUES (%s, %s, %s, %s, %s, %s, 'thorough', TRUE, TRUE, TRUE, 10) RETURNING id",
            (owner_id, is_public, name, embedding_model, parser, combine_sections),
        )["id"]
    return knowledge_base_id


def update_knowledge_base(
    db: Connection, knowledge_base_id: int, settings: dict[str, str | int | None], version: str
) -> bool:
    """Return False if it no longer has this version. An empty one always fits."""
    with db.transaction():
        saved = db.execute(
            "UPDATE knowledge_base SET name = %(name)s, parser = %(parser)s,"
            " is_public = coalesce(%(is_public)s, is_public), avatar = %(avatar)s,"
            " description = %(description)s, language = %(language)s,"
            " chunk_size = %(chunk_size)s, overlap = %(overlap)s, delimiters = %(delimiters)s,"
            " pdf_reader = %(pdf_reader)s, read_scans = %(read_scans)s,"
            " heading_level = %(heading_level)s,"
            " combine_sections = %(combine_sections)s, skip_page_edges = %(skip_page_edges)s,"
            " skip_contents = %(skip_contents)s, tables_apart = %(tables_apart)s,"
            " table_context = %(table_context)s, part_size = %(part_size)s,"
            " name_weight = %(name_weight)s,"
            " priority = %(priority)s, write_keywords = %(write_keywords)s,"
            " write_questions = %(write_questions)s, write_summary = %(write_summary)s,"
            " picture_limit = %(picture_limit)s, picture_prompt = %(picture_prompt)s"
            " WHERE id = %(id)s AND %(version)s IN ('', xmin::text)",
            {**settings, "id": knowledge_base_id, "version": version},
        )
    return saved.rowcount > 0


def can_change_model(db: Connection, knowledge_base_id: int) -> bool:
    """Tell whether nothing was embedded with the current model, or is about to be."""
    query = f"SELECT 1 FROM knowledge_base WHERE id = %s AND {_UNUSED}"  # noqa: S608
    return _one(db, query, (knowledge_base_id,)) is not None


def change_model(db: Connection, knowledge_base_id: int, embedding_model: str) -> bool:
    """Return whether the model was changed. See can_change_model."""
    query = (
        "UPDATE knowledge_base SET embedding_model = %s"  # noqa: S608
        f" WHERE id = %s AND {_UNUSED}"
    )
    with db.transaction():
        return db.execute(query, (embedding_model, knowledge_base_id)).rowcount == 1


def delete_knowledge_base(db: Connection, knowledge_base_id: int) -> None:
    with db.transaction():
        lock_documents(db, list_document_ids(db, knowledge_base_id))
        db.execute("DELETE FROM knowledge_base WHERE id = %s", (knowledge_base_id,))


def list_document_ids(db: Connection, knowledge_base_id: int) -> list[int]:
    rows = db.execute("SELECT id FROM document WHERE knowledge_base_id = %s", (knowledge_base_id,))
    return [row["id"] for row in rows]


def among(db: Connection, knowledge_base_id: int, document_ids: list[int]) -> list[int]:
    """Return those of the documents that are in this knowledge base."""
    rows = db.execute(
        "SELECT id FROM document WHERE knowledge_base_id = %s AND id = ANY(%s)",
        (knowledge_base_id, document_ids),
    )
    return [row["id"] for row in rows]


def list_documents(db: Connection, knowledge_base_id: int, limit: int, offset: int) -> list[Row]:
    return db.execute(
        "SELECT document.*, (SELECT count(*) FROM chunk WHERE document_id = document.id) AS chunks"
        " FROM document WHERE knowledge_base_id = %s ORDER BY id DESC LIMIT %s OFFSET %s",
        (knowledge_base_id, limit, offset),
    ).fetchall()


def list_failed_documents(db: Connection, account_id: int, limit: int) -> list[Row]:
    """Return the latest documents that could not be processed, where this person can open them."""
    return db.execute(
        "SELECT document.name, error, knowledge_base_id, knowledge_base.name AS knowledge_base_name"  # noqa: S608
        " FROM document JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        f" WHERE status = 'failed' AND {VISIBLE.format('knowledge_base')}"
        " ORDER BY document.id DESC LIMIT %(limit)s",
        {"account": account_id, "limit": limit},
    ).fetchall()


def list_users(db: Connection, base: Row, account_id: int) -> list[Row]:
    """Return the assistants that answer from a knowledge base.

    Visible tells whether this person may know about an assistant, and needs_public whether it
    stops answering from the knowledge base when that becomes private.
    """
    return db.execute(
        f"SELECT id, name, {VISIBLE.format('assistant')} AS visible,"  # noqa: S608
        " is_public OR owner_id <> %(owner)s AS needs_public"
        " FROM assistant JOIN assistant_knowledge ON assistant_id = id"
        " WHERE knowledge_base_id = %(base)s ORDER BY lower(name), id",
        {"base": base["id"], "owner": base["owner_id"], "account": account_id},
    ).fetchall()


def get_document(db: Connection, document_id: int) -> Row | None:
    """Return a document with the settings of its knowledge base."""
    return _one(
        db,
        "SELECT document.*, embedding_model, parser, chunk_size, overlap, delimiters,"
        " pdf_reader, read_scans, heading_level, combine_sections, skip_page_edges,"
        " skip_contents,"
        " tables_apart, table_context, part_size, name_weight,"
        " write_keywords, write_questions, write_summary, picture_limit, picture_prompt,"
        " language, owner_id, is_public,"
        " knowledge_base.name AS knowledge_base_name"
        " FROM document JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        " WHERE document.id = %s",
        (document_id,),
    )


def add_document(db: Connection, knowledge_base_id: int, name: str, kind: str, size: int) -> int:
    """Add a document. Runs in the caller's transaction, so its file is saved in the same step."""
    document_id: int = single(
        db,
        "INSERT INTO document (knowledge_base_id, name, kind, size) VALUES (%s, %s, %s, %s)"
        " RETURNING id",
        (knowledge_base_id, name, kind, size),
    )["id"]
    return document_id


def list_pages(db: Connection, source_id: int) -> list[Row]:
    """Return the documents that came from a data source."""
    return db.execute("SELECT * FROM document WHERE source_id = %s", (source_id,)).fetchall()


def add_page(db: Connection, knowledge_base_id: int, page: dict[str, Any]) -> int:
    """Add a page from a data source. Runs in the caller's transaction, like add_document."""
    document_id = add_document(db, knowledge_base_id, page["name"], page["kind"], page["size"])
    db.execute(
        "UPDATE document SET source_id = %(source_id)s, external_id = %(external_id)s"
        " WHERE id = %(id)s",
        {**page, "id": document_id},
    )
    update_page(db, document_id, page)
    return document_id


def update_page(db: Connection, document_id: int, page: dict[str, Any]) -> bool:
    """Save a page's new details in the caller's transaction. Return False if it was deleted."""
    updated = db.execute(
        "UPDATE document SET name = %(name)s, size = %(size)s, url = %(url)s,"
        " content_hash = %(content_hash)s, version = %(version)s WHERE id = %(id)s",
        {**page, "id": document_id},
    )
    return updated.rowcount == 1


def mark_outdated(db: Connection, document_id: int) -> None:
    db.execute("UPDATE document SET outdated = true WHERE id = %s", (document_id,))


def set_pages(db: Connection, document_id: int, pages: str) -> None:
    db.execute("UPDATE document SET pages = %s WHERE id = %s", (pages, document_id))


def set_status(db: Connection, document_id: int, status: str, error: str | None = None) -> None:
    with db.transaction():
        db.execute(
            "UPDATE document SET status = %s, error = %s WHERE id = %s",
            (status, error, document_id),
        )


def rename_document(db: Connection, document_id: int, name: str) -> None:
    with db.transaction():
        db.execute("UPDATE document SET name = %s WHERE id = %s", (name, document_id))


def lock_documents(db: Connection, document_ids: list[int]) -> list[int]:
    """Keep others from changing these documents until the end of the caller's transaction.

    Return those that still exist. The order is fixed, so two of these cannot wait for each other.
    """
    rows = db.execute(
        "SELECT id FROM document WHERE id = ANY(%s) ORDER BY id FOR UPDATE", (document_ids,)
    )
    return [row["id"] for row in rows]


def set_documents_enabled(db: Connection, document_ids: list[int], enabled: bool) -> None:
    with db.transaction():
        lock_documents(db, document_ids)
        db.execute("UPDATE document SET enabled = %s WHERE id = ANY(%s)", (enabled, document_ids))


def delete_documents(db: Connection, document_ids: list[int]) -> None:
    with db.transaction():
        lock_documents(db, document_ids)
        db.execute("DELETE FROM document WHERE id = ANY(%s)", (document_ids,))


@dataclass(frozen=True)
class Extras:
    """What the answer model wrote for a passage, to find it more easily."""

    keywords: str = ""
    # One on each line.
    questions: str = ""
    summary: str = ""


@dataclass(frozen=True)
class NewChunk:
    """A text with its entry in the search index, and the same for each of its parts."""

    point_id: str
    text: str
    parts: list[tuple[str, str]]
    extras: Extras = Extras()
    # The values of a table row by the ID of their label.
    labels: dict[int, str] = field(default_factory=dict)


def replace_chunks(
    db: Connection,
    document_id: int,
    chunks: list[NewChunk],
    note: str | None = None,
    columns: Sequence[str] = (),
) -> bool:
    """Swap in new chunks and mark the document ready, with a note for people.

    Return False if the document was deleted in the meantime.
    """
    with db.transaction():
        updated = db.execute(
            "UPDATE document SET status = 'ready', error = %s, columns = %s WHERE id = %s",
            (note, "\n".join(columns), document_id),
        )
        if updated.rowcount == 0:
            return False
        db.execute("DELETE FROM chunk WHERE document_id = %s", (document_id,))
        db.cursor().executemany(
            "INSERT INTO chunk"
            " (document_id, position, point_id, text, keywords, questions, summary, labels)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    document_id,
                    n,
                    chunk.point_id,
                    chunk.text,
                    *astuple(chunk.extras),
                    Jsonb(chunk.labels),
                )
                for n, chunk in enumerate(chunks, 1)
            ],
        )
        _add_parts(db, chunks)
    return True


def _add_parts(db: Connection, chunks: list[NewChunk]) -> None:
    db.cursor().executemany(
        "INSERT INTO chunk_part (point_id, chunk_id, text)"
        " SELECT %s, id, %s FROM chunk WHERE point_id = %s",
        [(point_id, text, chunk.point_id) for chunk in chunks for point_id, text in chunk.parts],
    )


def list_extras(db: Connection, document_id: int) -> dict[str, Extras]:
    rows = db.execute("SELECT * FROM written_extras WHERE document_id = %s", (document_id,))
    return {row["key"]: Extras(row["keywords"], row["questions"], row["summary"]) for row in rows}


def save_extras(db: Connection, document_id: int, key: str, extras: Extras) -> bool:
    """Return False if the document was deleted in the meantime."""
    with db.transaction():
        saved = db.execute(
            "INSERT INTO written_extras SELECT id, %s, %s, %s, %s FROM document WHERE id = %s",
            (key, *astuple(extras), document_id),
        )
    return saved.rowcount == 1


def forget_extras(db: Connection, document_id: int, keep: list[str]) -> None:
    """Remove what was written for texts that the document does not have any more."""
    with db.transaction():
        db.execute(
            "DELETE FROM written_extras WHERE document_id = %s AND key <> ALL(%s)",
            (document_id, keep),
        )


def list_descriptions(db: Connection, document_id: int) -> dict[str, str]:
    rows = db.execute(
        "SELECT key, text FROM described_picture WHERE document_id = %s", (document_id,)
    )
    return {row["key"]: row["text"] for row in rows}


def save_description(db: Connection, document_id: int, key: str, text: str) -> bool:
    """Return False if the document was deleted in the meantime."""
    with db.transaction():
        saved = db.execute(
            "INSERT INTO described_picture SELECT id, %s, %s FROM document WHERE id = %s",
            (key, text, document_id),
        )
    return saved.rowcount == 1


def forget_descriptions(db: Connection, document_id: int, keep: list[str]) -> None:
    """Remove what was written about pictures that the document does not have any more."""
    with db.transaction():
        db.execute(
            "DELETE FROM described_picture WHERE document_id = %s AND key <> ALL(%s)",
            (document_id, keep),
        )


def count_chunks(db: Connection, knowledge_base_id: int) -> int:
    count: int = single(
        db,
        "SELECT count(*) AS count FROM chunk JOIN document ON document.id = document_id"
        " WHERE knowledge_base_id = %s",
        (knowledge_base_id,),
    )["count"]
    return count


def list_chunks(
    db: Connection, document_id: int, words: str, limit: int, offset: int
) -> tuple[list[Row], int]:
    """Return one page of chunks containing the words, and how many there are in total."""
    total = single(
        db,
        "SELECT count(*) AS total FROM chunk"
        " WHERE document_id = %s AND strpos(lower(text), lower(%s)) > 0",
        (document_id, words),
    )["total"]
    rows = db.execute(
        "SELECT * FROM chunk WHERE document_id = %s AND strpos(lower(text), lower(%s)) > 0"
        " ORDER BY position LIMIT %s OFFSET %s",
        (document_id, words, limit, offset),
    ).fetchall()
    return rows, total


def get_chunk(db: Connection, chunk_id: int) -> Row | None:
    return _one(
        db,
        "SELECT chunk.*, document.name, kind, knowledge_base_id, embedding_model, part_size,"
        " delimiters, name_weight, owner_id, is_public,"
        " ARRAY(SELECT chunk_part.point_id FROM chunk_part WHERE chunk_id = chunk.id) AS parts"
        " FROM chunk"
        " JOIN document ON document.id = document_id"
        " JOIN knowledge_base ON knowledge_base.id = knowledge_base_id WHERE chunk.id = %s",
        (chunk_id,),
    )


def count_chunks_before(db: Connection, chunk: Row) -> int:
    count: int = single(
        db,
        "SELECT count(*) AS count FROM chunk WHERE document_id = %s AND position < %s",
        (chunk["document_id"], chunk["position"]),
    )["count"]
    return count


def add_chunk(db: Connection, document_id: int, chunk: NewChunk) -> None:
    with db.transaction():
        db.execute(
            "INSERT INTO chunk (document_id, position, point_id, text)"
            " SELECT %s, coalesce(max(position), 0) + 1, %s, %s FROM chunk WHERE document_id = %s",
            (document_id, chunk.point_id, chunk.text, document_id),
        )
        _add_parts(db, [chunk])


def update_chunk_text(db: Connection, chunk_id: int, chunk: NewChunk) -> None:
    with db.transaction():
        db.execute("DELETE FROM chunk_part WHERE chunk_id = %s", (chunk_id,))
        db.execute(
            "UPDATE chunk SET point_id = %s, text = %s, keywords = %s, questions = %s,"
            " summary = %s, labels = %s, revision = DEFAULT WHERE id = %s",
            (chunk.point_id, chunk.text, *astuple(chunk.extras), Jsonb(chunk.labels), chunk_id),
        )
        _add_parts(db, [chunk])


def set_chunk_enabled(db: Connection, chunk_id: int, enabled: bool) -> None:
    with db.transaction():
        db.execute(
            "UPDATE chunk SET enabled = %s, revision = DEFAULT WHERE id = %s", (enabled, chunk_id)
        )


def delete_chunk(db: Connection, chunk_id: int) -> None:
    with db.transaction():
        db.execute("DELETE FROM chunk WHERE id = %s", (chunk_id,))


def _one(db: Connection, sql: str, values: tuple[Any, ...]) -> Row | None:
    row: Row | None = db.execute(sql, values).fetchone()
    return row
