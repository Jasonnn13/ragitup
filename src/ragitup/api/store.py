from ragitup.db import Connection, Row, as_text
from ragitup.sharing import VISIBLE

# The column that says what a key opens.
ASSISTANT, KNOWLEDGE_BASE = "assistant_id", "knowledge_base_id"

# Keys that work: they have not ended, and their creator can still open what they open.
_WORKING = (
    " FROM api_key JOIN account ON account.id = account_id"
    " LEFT JOIN assistant ON assistant.id = assistant_id"
    " LEFT JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
    " WHERE (expires_at IS NULL OR expires_at > %(now)s) AND NOT disabled AND ("
    + " OR ".join(
        VISIBLE.format(table).replace("%(account)s", "account.id")
        for table in ("assistant", "knowledge_base")
    )
    + ")"
)


def add_key(
    db: Connection,
    account_id: int,
    column: str,
    item_id: int,
    name: str,
    token_hash: str,
    ending: str,
    expires_at: int | None,
) -> None:
    with db.transaction():
        db.execute(
            f"INSERT INTO api_key (account_id, {column}, name, token_hash, ending, expires_at)"  # noqa: S608
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (account_id, item_id, name, token_hash, ending, expires_at),
        )


def list_keys(db: Connection, column: str, item_id: int, now: int) -> list[Row]:
    """Return the keys with the name of their creator, newest first."""
    return db.execute(
        "SELECT api_key.id, account_id, username, name, ending,"  # noqa: S608
        f" {as_text('created_at')} AS created, {as_text('last_used_at')} AS used,"
        f" {as_text('expires_at - 1')} AS ends, coalesce(expires_at <= %s, FALSE) AS ended"
        " FROM api_key JOIN account ON account.id = account_id"
        f" WHERE {column} = %s ORDER BY api_key.id DESC",
        (now, item_id),
    ).fetchall()


def get_key(db: Connection, column: str, item_id: int, key_id: int) -> Row | None:
    row: Row | None = db.execute(
        f"SELECT id, account_id FROM api_key WHERE id = %s AND {column} = %s",  # noqa: S608
        (key_id, item_id),
    ).fetchone()
    return row


def delete_key(db: Connection, key_id: int) -> None:
    with db.transaction():
        db.execute("DELETE FROM api_key WHERE id = %s", (key_id,))


def list_own_keys(db: Connection, account_id: int, now: int) -> list[Row]:
    """Return the keys of one person that work, with the name of what they open."""
    return db.execute(
        "SELECT api_key.name, assistant_id, knowledge_base_id,"
        " coalesce(assistant.name, knowledge_base.name) AS opens"
        + _WORKING
        + " AND account_id = %(account)s ORDER BY api_key.id DESC",
        {"account": account_id, "now": now},
    ).fetchall()


def find_key(db: Connection, token_hash: str, now: int) -> Row | None:
    row: Row | None = db.execute(
        "SELECT api_key.id, account_id, assistant_id, knowledge_base_id"
        + _WORKING
        + " AND token_hash = %(token_hash)s",
        {"token_hash": token_hash, "now": now},
    ).fetchone()
    return row


def save_use(db: Connection, key_id: int, now: int) -> None:
    """Remember when a key was used, at most once a minute."""
    with db.transaction():
        db.execute(
            "UPDATE api_key SET last_used_at = %s"
            " WHERE id = %s AND coalesce(last_used_at, 0) < %s - 60",
            (now, key_id, now),
        )
