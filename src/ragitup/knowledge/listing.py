"""Finds files by name, status and label, in one or in all knowledge bases."""

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlencode

from ragitup.db import Connection, Row, single
from ragitup.sharing import VISIBLE

FILES_PER_PAGE = 100
MAX_CHOICES = 100
STATUSES = {
    "ready": "Ready",
    "working": "Waiting or being read",
    "failed": "Failed",
    "outdated": "Not processed yet",
    "off": "Turned off",
}
SORTS = {
    "new": "Newest first",
    "old": "Oldest first",
    "name": "Name",
    "large": "Largest first",
}

_STATUS = {
    "ready": "status = 'ready' AND NOT outdated AND enabled",
    "working": "status IN ('waiting', 'processing') AND NOT outdated",
    "failed": "status = 'failed' AND NOT outdated",
    "outdated": "outdated",
    "off": "NOT enabled",
}
_ORDER = {
    "new": "document.id DESC",
    "old": "document.id",
    "name": "lower(document.name), document.id",
    "large": "size DESC, document.id",
}


@dataclass(frozen=True)
class Filter:
    """What somebody chose above a list of files. Unknown choices count as none."""

    q: str = ""
    status: str = ""
    sort: str = "new"
    base: int = 0
    # A name and a value, as in "Department=HR". Without a value it means files that have none.
    label: str = ""

    @property
    def query(self) -> str:
        """The same choices for an address, or nothing if there are none."""
        usual = asdict(Filter())
        return urlencode({key: value for key, value in asdict(self).items() if value != usual[key]})

    @property
    def narrows(self) -> bool:
        """Whether some files may be left out."""
        return self != Filter(sort=self.sort)


def list_files(
    db: Connection, account_id: int, wanted: Filter, page: int = 1
) -> tuple[Sequence[Row], int]:
    """Return one page of the files that this person can open, and how many there are in total."""
    label, _, value = wanted.label.partition("=")
    where = [VISIBLE.format("knowledge_base")]
    if wanted.base:
        where.append("knowledge_base_id = %(base)s")
    if wanted.q:
        where.append("strpos(lower(document.name), lower(%(q)s)) > 0")
    if wanted.status:
        where.append(f"({_STATUS[wanted.status]})")
    if wanted.label:
        where.append(
            "knowledge_base_id IN (SELECT knowledge_base_id FROM label"
            " WHERE lower(name) = lower(%(label)s))"
        )
        with_label = (
            "document.id IN (SELECT document_id FROM document_label JOIN label ON label.id ="
            " label_id WHERE lower(name) = lower(%(label)s) AND value {} %(value)s)"
        )
        where.append(with_label.format("=") if value else f"NOT {with_label.format('<>')}")
    source = (
        " FROM document JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        f" WHERE {' AND '.join(where)}"
    )
    values: dict[str, Any] = {
        "account": account_id,
        "base": wanted.base,
        "q": wanted.q,
        "label": label,
        "value": value,
        "limit": FILES_PER_PAGE,
        "offset": (page - 1) * FILES_PER_PAGE,
    }
    total: int = single(db, f"SELECT count(*) AS total{source}", values)["total"]  # noqa: S608
    rows = db.execute(
        "SELECT document.*, knowledge_base.name AS knowledge_base_name,"  # noqa: S608
        " (SELECT count(*) FROM chunk WHERE document_id = document.id) AS chunks,"
        " ARRAY(SELECT label.name || ': ' || value FROM document_label"
        " JOIN label ON label.id = label_id WHERE document_id = document.id AND value <> ''"
        " ORDER BY lower(label.name)) AS labels"
        f"{source} ORDER BY {_ORDER[wanted.sort]} LIMIT %(limit)s OFFSET %(offset)s",
        values,
    ).fetchall()
    return rows, total


def label_choices(db: Connection, account_id: int, base_id: int = 0) -> dict[str, list[str]]:
    """Return the names of the labels that this person can see, each with its values in use.

    Labels with the same name in several knowledge bases count as one. Of a label with many
    values, only the most frequent ones are returned.
    """
    rows = db.execute(
        "WITH used AS (SELECT lower(label.name) AS key, min(label.name) AS name, value,"  # noqa: S608
        " row_number() OVER (PARTITION BY lower(label.name) ORDER BY count(document_id) DESC,"
        " value) AS place FROM label JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        " LEFT JOIN document_label ON label_id = label.id AND value <> ''"
        f" WHERE {VISIBLE.format('knowledge_base')} AND %(base)s IN (0, knowledge_base_id)"
        " GROUP BY lower(label.name), value)"
        " SELECT key, name, value FROM used WHERE place <= %(most)s ORDER BY key, lower(value)",
        {"account": account_id, "base": base_id, "most": MAX_CHOICES},
    ).fetchall()
    names: dict[str, str] = {}
    choices: dict[str, list[str]] = {}
    for row in rows:
        values = choices.setdefault(names.setdefault(row["key"], row["name"]), [])
        if row["value"]:
            values.append(row["value"])
    return choices
