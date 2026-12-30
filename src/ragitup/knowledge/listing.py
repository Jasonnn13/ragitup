"""Finds files by name, status and label, in one or in all knowledge bases."""

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlencode

from ragitup.db import Connection, Row, single
from ragitup.sharing import VISIBLE

FILES_PER_PAGE = 100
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
    where = [VISIBLE.format("knowledge_base")]
    if wanted.base:
        where.append("knowledge_base_id = %(base)s")
    if wanted.q:
        where.append("strpos(lower(document.name), lower(%(q)s)) > 0")
    if wanted.status:
        where.append(f"({_STATUS[wanted.status]})")
    source = (
        " FROM document JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        f" WHERE {' AND '.join(where)}"
    )
    values: dict[str, Any] = {
        "account": account_id,
        "base": wanted.base,
        "q": wanted.q,
        "limit": FILES_PER_PAGE,
        "offset": (page - 1) * FILES_PER_PAGE,
    }
    total: int = single(db, f"SELECT count(*) AS total{source}", values)["total"]  # noqa: S608
    rows = db.execute(
        "SELECT document.*, knowledge_base.name AS knowledge_base_name,"  # noqa: S608
        " (SELECT count(*) FROM chunk WHERE document_id = document.id) AS chunks"
        f"{source} ORDER BY {_ORDER[wanted.sort]} LIMIT %(limit)s OFFSET %(offset)s",
        values,
    ).fetchall()
    return rows, total
