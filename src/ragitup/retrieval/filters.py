"""Decides by their labels which files and table rows a search may use."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from typing import Any

from ragitup.db import Connection, Row
from ragitup.forms import FormError
from ragitup.knowledge.labels import valid_value

TESTS = {
    "=": "is",
    "!=": "is not",
    ">=": "is at least",
    "<=": "is at most",
}
TODAY = "today"
MAX_CONDITIONS = 10
# The name of a label never contains "=", so the first one belongs to the comparison.
_LINE = re.compile(r"([^=]+?)\s*(!=|>=|<=|=)\s*(\S.*)")


@dataclass(frozen=True)
class Condition:
    label: str
    test: str
    value: str

    def __str__(self) -> str:
        return f"{self.label} {self.test} {self.value}"

    @property
    def shown(self) -> str:
        return f"{self.label} {TESTS[self.test]} {self.value}"


@dataclass(frozen=True)
class FileFilter:
    """Conditions that a file must meet. Without any, every file may be used.

    A file has to meet all of them. Only of several with "is" for the same label, one is enough.
    If a label takes its value from a column, each row of a table with this column has to meet
    them by its own value.
    """

    conditions: tuple[Condition, ...] = ()
    # Whether a file or row without a value meets a condition, if its knowledge base has the label.
    missing: bool = False

    @property
    def text(self) -> str:
        return "\n".join(map(str, self.conditions))

    def where(self, rows: bool = False) -> tuple[str, dict[str, Any]]:
        """Return the condition for a query with the table document, and its values.

        With rows, the query also has the table chunk, and the values of table rows count.
        A label that is gone, or cannot be compared like this, leaves its files out.
        """
        parts = []
        values: dict[str, Any] = {"filter_missing": self.missing}

        def group(condition: Condition) -> tuple[str, str]:
            return condition.label.lower(), condition.test

        for (_, test), same in groupby(sorted(self.conditions, key=group), group):
            each = []
            for condition in same:
                name = f"filter_{len(values)}"
                values |= _values(name, condition)
                each.append(
                    _EXISTS.format(
                        name=name,
                        test=_SQL[test],
                        equal=test in ("=", "!="),
                        value=_ROW_VALUE if rows else "document_label.value",
                    )
                )
            parts.append(f"({(' OR ' if test == '=' else ' AND ').join(each)})")
        return " AND ".join(parts) or "TRUE", values


# The keys are the only comparisons that become part of a query.
_SQL = {"=": "=", "!=": "<>", ">=": ">=", "<=": "<="}
# An empty cell counts too, so that such a row does not get the value of its file.
_ROW_VALUE = (
    "coalesce(CASE WHEN from_column <> '' THEN chunk.labels ->> label.id::text END,"
    " document_label.value)"
)
_EXISTS = (
    "EXISTS (SELECT 1 FROM label"
    " LEFT JOIN document_label ON label_id = label.id AND document_label.document_id = document.id"
    " CROSS JOIN LATERAL (SELECT {value} AS value) AS known"
    " WHERE label.knowledge_base_id = document.knowledge_base_id"
    " AND lower(label.name) = lower(%({name}_label)s)"
    " AND CASE WHEN coalesce(known.value, '') = '' THEN %(filter_missing)s"
    " WHEN label.kind = 'number' THEN known.value::numeric {test} %({name}_number)s::numeric"
    " WHEN label.kind = 'date' THEN known.value {test} %({name}_date)s::text"
    " ELSE {equal} AND lower(known.value) {test} lower(%({name}_text)s) END)"
)


def _values(name: str, condition: Condition) -> dict[str, Any]:
    values: dict[str, Any] = {
        f"{name}_label": condition.label,
        f"{name}_text": condition.value,
    }
    for kind in ("number", "date"):
        # Nothing compares with NULL, so a value of another kind leaves the file out.
        try:
            values[f"{name}_{kind}"] = _fitting(condition, {"kind": kind, "name": ""})
        except FormError:
            values[f"{name}_{kind}"] = None
    return values


def _fitting(condition: Condition, label: Row) -> str:
    """Return the value as this label would save it."""
    if label["kind"] == "date" and condition.value.lower() == TODAY:
        return date.today().isoformat()
    return valid_value(label, condition.value)


def read_filter(lines: str | Sequence[str], missing: bool = False) -> FileFilter:
    """Read conditions like "Department = HR"."""
    conditions = []
    for line in lines.splitlines() if isinstance(lines, str) else lines:
        found = _LINE.fullmatch(" ".join(line.split()))
        if found is None:
            raise FormError(
                "Write each condition like “Department = HR” or “Valid until >= today”."
            )
        conditions.append(Condition(found[1], found[2], found[3]))
    return FileFilter(tuple(conditions), missing)


def filter_from_form(
    labels: Iterable[str], tests: Iterable[str], values: Iterable[str], missing: str
) -> FileFilter:
    """Read the rows of a form. A row without a label is not used."""
    conditions = []
    for label, test, value in zip(labels, tests, values, strict=False):
        label, value = " ".join(label.split()), " ".join(value.split())
        if not label:
            if value:
                raise FormError(f"Choose the label that should have the value “{value}”.")
            continue
        if not value:
            raise FormError(f"Enter the value that “{label}” should be compared with.")
        if test not in TESTS or "=" in label:
            raise FormError(f"Choose how “{label}” should be compared.")
        conditions.append(Condition(label, test, value))
    return FileFilter(tuple(conditions), bool(missing))


def check_filter(db: Connection, knowledge_base_ids: list[int], wanted: FileFilter) -> None:
    """Refuse conditions that no file of these knowledge bases could ever meet."""
    if len(wanted.conditions) > MAX_CONDITIONS:
        raise FormError(f"Use at most {MAX_CONDITIONS} conditions for labels.")
    for condition in wanted.conditions:
        labels = db.execute(
            "SELECT * FROM label WHERE knowledge_base_id = ANY(%s) AND lower(name) = lower(%s)",
            (knowledge_base_ids, condition.label),
        ).fetchall()
        problem = f"No chosen knowledge base has the label “{condition.label}”."
        for label in labels:
            try:
                _fitting(condition, label)
            except FormError as error:
                problem = str(error)
                continue
            if condition.test in ("=", "!=") or label["kind"] in ("date", "number"):
                break
            problem = f"“{label['name']}” can only be compared with “is” and “is not”."
        else:
            raise FormError(problem)


def left_out(
    db: Connection, knowledge_base_ids: list[int], wanted: FileFilter
) -> tuple[list[int], list[str]]:
    """Return the files that a search must ignore, and the search entries of table rows.

    So they do not take the place of others.
    """
    by_file, values = wanted.where()
    by_row, _ = wanted.where(rows=True)
    values |= {
        "bases": knowledge_base_ids,
        "names": [condition.label.lower() for condition in wanted.conditions],
    }
    # Only here can the passages of a file differ. All others are decided once for each file.
    has_rows = (
        "(columns <> '' AND EXISTS (SELECT 1 FROM label WHERE from_column <> ''"
        " AND label.knowledge_base_id = document.knowledge_base_id"
        " AND lower(label.name) = ANY(%(names)s)))"
    )
    files = db.execute(
        "SELECT id FROM document WHERE knowledge_base_id = ANY(%(bases)s)"  # noqa: S608
        f" AND NOT (enabled AND ({has_rows} OR {by_file}))",
        values,
    ).fetchall()
    # shortcut: each search sends them to Qdrant, which takes 1 second for 100,000. Above that,
    # write the labels into its entries.
    entries = db.execute(
        "WITH ignored AS MATERIALIZED (SELECT chunk.id, point_id FROM chunk"  # noqa: S608
        " JOIN document ON document.id = chunk.document_id"
        f" WHERE knowledge_base_id = ANY(%(bases)s) AND document.enabled AND {has_rows}"
        f" AND NOT ({by_row}))"
        " SELECT point_id FROM ignored UNION ALL"
        " SELECT chunk_part.point_id FROM ignored JOIN chunk_part ON chunk_id = ignored.id",
        values,
    ).fetchall()
    return [row["id"] for row in files], [row["point_id"] for row in entries]


def failing(db: Connection, chunk_id: int, wanted: FileFilter) -> list[Condition]:
    """Return the conditions that a passage does not meet, by its own labels or its file's."""
    groups: dict[tuple[str, str], list[Condition]] = {}
    for condition in wanted.conditions:
        groups.setdefault((condition.label.lower(), condition.test), []).append(condition)
    failed = []
    for same in groups.values():
        where, values = FileFilter(tuple(same), wanted.missing).where(rows=True)
        query = (
            "SELECT 1 FROM chunk JOIN document ON document.id = chunk.document_id"  # noqa: S608
            f" WHERE chunk.id = %(chunk)s AND {where}"
        )
        if db.execute(query, values | {"chunk": chunk_id}).fetchone() is None:
            failed += same
    return failed


def row_value(db: Connection, chunk_id: int, label: str) -> str | None:
    """Return the value of a table row. None if the value of its file counts."""
    row = db.execute(
        "SELECT chunk.labels ->> label.id::text AS value FROM chunk"
        " JOIN document ON document.id = chunk.document_id JOIN label USING (knowledge_base_id)"
        " WHERE chunk.id = %s AND lower(label.name) = lower(%s) AND from_column <> ''",
        (chunk_id, label),
    ).fetchone()
    return row["value"] if row else None
