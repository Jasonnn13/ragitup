"""Decides who may open something: the owner, and everyone with an account if it is public."""

from fastapi import HTTPException

from ragitup.db import Connection, Row, single

# For queries that have the ID of an account as a parameter. The table's name goes in the braces.
VISIBLE = "({0}.is_public OR {0}.owner_id = %(account)s)"


def opened(item: Row | None, account: Row) -> Row:
    """Return what someone wants to open. What is private looks as if it did not exist."""
    if item is None or not (item["is_public"] or is_owner(item, account)):
        raise HTTPException(404)
    return item


def is_owner(item: Row, account: Row) -> bool:
    return bool(item["owner_id"] == account["id"])


def owned_by(item: Row, account: Row) -> Row:
    """Return an item if this person may delete it."""
    if not is_owner(item, account):
        raise HTTPException(403, "Only the owner can do this")
    return item


def count_owned(db: Connection, account_id: int) -> Row:
    return single(
        db,
        "SELECT (SELECT count(*) FROM knowledge_base WHERE owner_id = %(account)s) AS bases,"
        " (SELECT count(*) FROM assistant WHERE owner_id = %(account)s) AS assistants",
        {"account": account_id},
    )


def hand_over(db: Connection, account_id: int, heir_id: int) -> None:
    """Make someone else the owner of everything that an account owns."""
    for table in ("knowledge_base", "assistant"):
        query = f"UPDATE {table} SET owner_id = %s WHERE owner_id = %s"  # noqa: S608
        db.execute(query, (heir_id, account_id))
