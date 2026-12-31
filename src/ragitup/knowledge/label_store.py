from ragitup.db import Connection, Row, single


def list_labels(db: Connection, knowledge_base_id: int) -> list[Row]:
    """Return the labels of a knowledge base, with the number of files that have a value."""
    return db.execute(
        "SELECT label.*, (SELECT count(*) FROM document_label"
        " WHERE label_id = label.id AND value <> '') AS files"
        " FROM label WHERE knowledge_base_id = %s ORDER BY lower(name), id",
        (knowledge_base_id,),
    ).fetchall()


def count_rows(db: Connection, knowledge_base_id: int) -> dict[int, int]:
    """Return how many table rows have a value, by the ID of the label."""
    rows = db.execute(
        "SELECT key::bigint AS label_id, count(*) AS rows FROM chunk"
        " JOIN document ON document.id = document_id, jsonb_each_text(chunk.labels)"
        " WHERE knowledge_base_id = %s AND value <> '' GROUP BY key",
        (knowledge_base_id,),
    )
    return {row["label_id"]: row["rows"] for row in rows}


def list_columns(db: Connection, knowledge_base_id: int) -> list[str]:
    """Return the names of the columns that the tables of a knowledge base have."""
    rows = db.execute(
        "SELECT min(found) AS name FROM document,"
        " unnest(string_to_array(columns, E'\\n')) AS found"
        " WHERE knowledge_base_id = %s GROUP BY lower(found) ORDER BY lower(found)",
        (knowledge_base_id,),
    )
    return [row["name"] for row in rows]


def get_label(db: Connection, label_id: int) -> Row | None:
    """Return a label with what decides who may open its knowledge base."""
    row: Row | None = db.execute(
        "SELECT label.*, owner_id, is_public FROM label"
        " JOIN knowledge_base ON knowledge_base.id = knowledge_base_id WHERE label.id = %s",
        (label_id,),
    ).fetchone()
    return row


def save_label(db: Connection, label: Row) -> int:
    """Add a label, or change the one with this ID. Its kind never changes."""
    if label["id"] is None:
        query = (
            "INSERT INTO label (knowledge_base_id, name, kind, options, description, written,"
            " from_column, searched)"
            " VALUES (%(knowledge_base_id)s, %(name)s, %(kind)s, %(options)s, %(description)s,"
            " %(written)s, %(from_column)s, %(searched)s) RETURNING id"
        )
    else:
        query = (
            "UPDATE label SET name = %(name)s, options = %(options)s,"
            " description = %(description)s, written = %(written)s,"
            " from_column = %(from_column)s, searched = %(searched)s"
            " WHERE id = %(id)s RETURNING id"
        )
    with db.transaction():
        label_id: int = single(db, query, label)["id"]
    return label_id


def delete_label(db: Connection, label_id: int) -> None:
    with db.transaction():
        db.execute("DELETE FROM label WHERE id = %s", (label_id,))


def used_values(db: Connection, label_id: int) -> dict[str, int]:
    """Return how many files have each value."""
    rows = db.execute(
        "SELECT value, count(*) AS files FROM document_label"
        " WHERE label_id = %s AND value <> '' GROUP BY value ORDER BY value",
        (label_id,),
    )
    return {row["value"]: row["files"] for row in rows}


def list_values(db: Connection, document_id: int) -> dict[int, Row]:
    """Return the values of a file by the ID of their label."""
    rows = db.execute("SELECT * FROM document_label WHERE document_id = %s", (document_id,))
    return {row["label_id"]: row for row in rows}


def set_values(db: Connection, document_ids: list[int], values: dict[int, str]) -> None:
    """Save what a person chose for these files, also if it is empty."""
    with db.transaction():
        for label_id, value in values.items():
            db.execute(
                "INSERT INTO document_label (document_id, label_id, value, written)"
                " SELECT id, %s, %s, FALSE FROM document WHERE id = ANY(%s)"
                " ON CONFLICT (document_id, label_id)"
                " DO UPDATE SET value = EXCLUDED.value, written = FALSE",
                (label_id, value, document_ids),
            )


def replace_written(db: Connection, document_id: int, values: dict[int, str]) -> None:
    """Save what the answer model wrote for a file. What a person chose stays."""
    with db.transaction():
        db.execute(
            "DELETE FROM document_label WHERE document_id = %s AND label_id = ANY(%s) AND written",
            (document_id, list(values)),
        )
        for label_id, value in values.items():
            if value:
                # Nothing is saved if the file or the label was deleted in the meantime.
                db.execute(
                    "INSERT INTO document_label (document_id, label_id, value, written)"
                    " SELECT document.id, label.id, %s, TRUE FROM document, label"
                    " WHERE document.id = %s AND label.id = %s ON CONFLICT DO NOTHING",
                    (value, document_id, label_id),
                )
