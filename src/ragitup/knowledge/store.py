import sqlite3
from typing import Any

_UNUSED = (
    "NOT EXISTS (SELECT 1 FROM document WHERE knowledge_base_id = knowledge_base.id"
    " AND (id IN (SELECT document_id FROM chunk) OR id IN (SELECT document_id FROM job)))"
)


def list_knowledge_bases(db: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return all knowledge bases with their number of files, and how many of those failed."""
    return db.execute(
        "SELECT knowledge_base.id, knowledge_base.name, count(document.id) AS files,"
        " count(*) FILTER (WHERE status = 'failed') AS failed"
        " FROM knowledge_base LEFT JOIN document ON knowledge_base_id = knowledge_base.id"
        " GROUP BY knowledge_base.id ORDER BY knowledge_base.name COLLATE NOCASE"
    ).fetchall()


def get_knowledge_base(db: sqlite3.Connection, knowledge_base_id: int) -> sqlite3.Row | None:
    return _one(db, "SELECT * FROM knowledge_base WHERE id = ?", (knowledge_base_id,))


def add_knowledge_base(
    db: sqlite3.Connection, name: str, embedding_model: str, parser: str = "general"
) -> int:
    with db:
        cursor = db.execute(
            "INSERT INTO knowledge_base (name, embedding_model, parser) VALUES (?, ?, ?)",
            (name, embedding_model, parser),
        )
    assert cursor.lastrowid is not None  # noqa: S101
    return cursor.lastrowid


def update_knowledge_base(
    db: sqlite3.Connection, knowledge_base_id: int, settings: dict[str, str | int]
) -> None:
    with db:
        db.execute(
            "UPDATE knowledge_base SET name = :name, parser = :parser, chunk_size = :chunk_size,"
            " overlap = :overlap, delimiters = :delimiters WHERE id = :id",
            {**settings, "id": knowledge_base_id},
        )


def can_change_model(db: sqlite3.Connection, knowledge_base_id: int) -> bool:
    """Tell whether nothing was embedded with the current model, or is about to be."""
    query = f"SELECT 1 FROM knowledge_base WHERE id = ? AND {_UNUSED}"  # noqa: S608
    return _one(db, query, (knowledge_base_id,)) is not None


def change_model(db: sqlite3.Connection, knowledge_base_id: int, embedding_model: str) -> bool:
    """Return whether the model was changed. See can_change_model."""
    query = f"UPDATE knowledge_base SET embedding_model = ? WHERE id = ? AND {_UNUSED}"  # noqa: S608
    with db:
        return db.execute(query, (embedding_model, knowledge_base_id)).rowcount == 1


def delete_knowledge_base(db: sqlite3.Connection, knowledge_base_id: int) -> None:
    with db:
        db.execute("DELETE FROM knowledge_base WHERE id = ?", (knowledge_base_id,))


def list_document_ids(db: sqlite3.Connection, knowledge_base_id: int) -> list[int]:
    rows = db.execute("SELECT id FROM document WHERE knowledge_base_id = ?", (knowledge_base_id,))
    return [row["id"] for row in rows]


def list_documents(
    db: sqlite3.Connection, knowledge_base_id: int, limit: int, offset: int
) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT document.*, (SELECT count(*) FROM chunk WHERE document_id = document.id) AS chunks"
        " FROM document WHERE knowledge_base_id = ? ORDER BY id DESC LIMIT ? OFFSET ?",
        (knowledge_base_id, limit, offset),
    ).fetchall()


def list_failed_documents(db: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    """Return the latest documents that could not be processed, in all knowledge bases."""
    return db.execute(
        "SELECT document.name, error, knowledge_base_id, knowledge_base.name AS knowledge_base_name"
        " FROM document JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        " WHERE status = 'failed' ORDER BY document.id DESC LIMIT ?",
        (limit,),
    ).fetchall()


def list_users(db: sqlite3.Connection, knowledge_base_id: int) -> list[sqlite3.Row]:
    """Return the assistants that answer from a knowledge base."""
    return db.execute(
        "SELECT id, name FROM assistant JOIN assistant_knowledge_base ON assistant_id = id"
        " WHERE knowledge_base_id = ? ORDER BY name COLLATE NOCASE",
        (knowledge_base_id,),
    ).fetchall()


def get_document(db: sqlite3.Connection, document_id: int) -> sqlite3.Row | None:
    """Return a document with the settings of its knowledge base."""
    return _one(
        db,
        "SELECT document.*, embedding_model, parser, chunk_size, overlap, delimiters,"
        " knowledge_base.name AS knowledge_base_name"
        " FROM document JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        " WHERE document.id = ?",
        (document_id,),
    )


def add_document(
    db: sqlite3.Connection, knowledge_base_id: int, name: str, kind: str, size: int
) -> int:
    """Add a document without committing, so its file can be saved in the same step."""
    cursor = db.execute(
        "INSERT INTO document (knowledge_base_id, name, kind, size) VALUES (?, ?, ?, ?)",
        (knowledge_base_id, name, kind, size),
    )
    assert cursor.lastrowid is not None  # noqa: S101
    return cursor.lastrowid


def list_pages(db: sqlite3.Connection, source_id: int) -> list[sqlite3.Row]:
    """Return the documents that came from a data source."""
    return db.execute("SELECT * FROM document WHERE source_id = ?", (source_id,)).fetchall()


def add_page(db: sqlite3.Connection, knowledge_base_id: int, page: dict[str, Any]) -> int:
    """Add a page from a data source without committing, like add_document."""
    document_id = add_document(db, knowledge_base_id, page["name"], "txt", page["size"])
    db.execute(
        "UPDATE document SET source_id = :source_id, external_id = :external_id WHERE id = :id",
        {**page, "id": document_id},
    )
    update_page(db, document_id, page)
    return document_id


def update_page(db: sqlite3.Connection, document_id: int, page: dict[str, Any]) -> bool:
    """Save a page's new details without committing. Return False if it was deleted."""
    updated = db.execute(
        "UPDATE document SET name = :name, size = :size, url = :url,"
        " content_hash = :content_hash, version = :version WHERE id = :id",
        {**page, "id": document_id},
    )
    return updated.rowcount == 1


def mark_outdated(db: sqlite3.Connection, document_id: int) -> None:
    db.execute("UPDATE document SET outdated = 1 WHERE id = ?", (document_id,))


def set_status(
    db: sqlite3.Connection, document_id: int, status: str, error: str | None = None
) -> None:
    with db:
        db.execute(
            "UPDATE document SET status = ?, error = ? WHERE id = ?", (status, error, document_id)
        )


def delete_document(db: sqlite3.Connection, document_id: int) -> None:
    with db:
        db.execute("DELETE FROM document WHERE id = ?", (document_id,))


def replace_chunks(db: sqlite3.Connection, document_id: int, chunks: list[tuple[str, str]]) -> bool:
    """Swap in new (point ID, text) chunks and mark the document ready.

    Return False if the document was deleted in the meantime.
    """
    with db:
        updated = db.execute(
            "UPDATE document SET status = 'ready', error = NULL WHERE id = ?", (document_id,)
        )
        if updated.rowcount == 0:
            return False
        db.execute("DELETE FROM chunk WHERE document_id = ?", (document_id,))
        db.executemany(
            "INSERT INTO chunk (document_id, position, point_id, text) VALUES (?, ?, ?, ?)",
            [(document_id, n, point_id, text) for n, (point_id, text) in enumerate(chunks, 1)],
        )
    return True


def list_chunks(
    db: sqlite3.Connection, document_id: int, words: str, limit: int, offset: int
) -> tuple[list[sqlite3.Row], int]:
    """Return one page of chunks containing the words, and how many there are in total."""
    total = db.execute(
        "SELECT count(*) FROM chunk WHERE document_id = ? AND instr(lower(text), lower(?)) > 0",
        (document_id, words),
    ).fetchone()[0]
    rows = db.execute(
        "SELECT * FROM chunk WHERE document_id = ? AND instr(lower(text), lower(?)) > 0"
        " ORDER BY position LIMIT ? OFFSET ?",
        (document_id, words, limit, offset),
    ).fetchall()
    return rows, total


def get_chunk(db: sqlite3.Connection, chunk_id: int) -> sqlite3.Row | None:
    return _one(
        db,
        "SELECT chunk.*, knowledge_base_id, embedding_model FROM chunk"
        " JOIN document ON document.id = document_id"
        " JOIN knowledge_base ON knowledge_base.id = knowledge_base_id WHERE chunk.id = ?",
        (chunk_id,),
    )


def count_chunks_before(db: sqlite3.Connection, chunk: sqlite3.Row) -> int:
    count: int = db.execute(
        "SELECT count(*) FROM chunk WHERE document_id = ? AND position < ?",
        (chunk["document_id"], chunk["position"]),
    ).fetchone()[0]
    return count


def add_chunk(db: sqlite3.Connection, document_id: int, point_id: str, text: str) -> None:
    with db:
        db.execute(
            "INSERT INTO chunk (document_id, position, point_id, text)"
            " SELECT ?, coalesce(max(position), 0) + 1, ?, ? FROM chunk WHERE document_id = ?",
            (document_id, point_id, text, document_id),
        )


def update_chunk_text(db: sqlite3.Connection, chunk_id: int, point_id: str, text: str) -> None:
    with db:
        db.execute(
            "UPDATE chunk SET point_id = ?, text = ? WHERE id = ?", (point_id, text, chunk_id)
        )


def set_chunk_enabled(db: sqlite3.Connection, chunk_id: int, enabled: bool) -> None:
    with db:
        db.execute("UPDATE chunk SET enabled = ? WHERE id = ?", (enabled, chunk_id))


def delete_chunk(db: sqlite3.Connection, chunk_id: int) -> None:
    with db:
        db.execute("DELETE FROM chunk WHERE id = ?", (chunk_id,))


def _one(db: sqlite3.Connection, sql: str, values: tuple[Any, ...]) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(sql, values).fetchone()
    return row
