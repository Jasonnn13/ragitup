"""Decides by their labels which files a search may use."""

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
    """

    conditions: tuple[Condition, ...] = ()
    # Whether a file without a value meets a condition, if its knowledge base has the label.
    missing: bool = False

    @property
    def text(self) -> str:
        return "\n".join(map(str, self.conditions))

    def where(self) -> tuple[str, dict[str, Any]]:
        """Return the condition for a query with the table document, and its values.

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
                each.append(_EXISTS.format(name=name, test=_SQL[test], equal=test in ("=", "!=")))
            parts.append(f"({(' OR ' if test == '=' else ' AND ').join(each)})")
        return " AND ".join(parts) or "TRUE", values


# The keys are the only comparisons that become part of a query.
_SQL = {"=": "=", "!=": "<>", ">=": ">=", "<=": "<="}
_EXISTS = (
    "EXISTS (SELECT 1 FROM label"
    " LEFT JOIN document_label ON label_id = label.id AND document_id = document.id"
    " WHERE label.knowledge_base_id = document.knowledge_base_id"
    " AND lower(label.name) = lower(%({name}_label)s)"
    " AND CASE WHEN coalesce(value, '') = '' THEN %(filter_missing)s"
    " WHEN label.kind = 'number' THEN value::numeric {test} %({name}_number)s::numeric"
    " WHEN label.kind = 'date' THEN value {test} %({name}_date)s::text"
    " ELSE {equal} AND lower(value) {test} lower(%({name}_text)s) END)"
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


def failing(db: Connection, document_id: int, wanted: FileFilter) -> list[Condition]:
    """Return the conditions that a file does not meet."""
    groups: dict[tuple[str, str], list[Condition]] = {}
    for condition in wanted.conditions:
        groups.setdefault((condition.label.lower(), condition.test), []).append(condition)
    failed = []
    for same in groups.values():
        where, values = FileFilter(tuple(same), wanted.missing).where()
        query = f"SELECT 1 FROM document WHERE id = %(document)s AND {where}"  # noqa: S608
        if db.execute(query, values | {"document": document_id}).fetchone() is None:
            failed += same
    return failed
