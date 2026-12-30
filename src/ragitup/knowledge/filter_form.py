"""The rows of a form in which people choose files by their labels."""

from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, Form

from ragitup.db import Connection
from ragitup.knowledge.listing import label_choices
from ragitup.retrieval.filters import MAX_CONDITIONS, TESTS, FileFilter, filter_from_form

_EMPTY = 2


@dataclass(frozen=True)
class FilterForm:
    """The fields as text. The lists have one item for each row."""

    labels: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    values: list[str] = field(default_factory=list)
    missing: str = ""

    def read(self) -> FileFilter:
        return filter_from_form(self.labels, self.tests, self.values, self.missing)


def get_filter_form(
    filter_label: Annotated[list[str], Form()] = [],  # noqa: B006
    filter_test: Annotated[list[str], Form()] = [],  # noqa: B006
    filter_value: Annotated[list[str], Form()] = [],  # noqa: B006
    filter_missing: Annotated[str, Form()] = "",
) -> FilterForm:
    return FilterForm(filter_label, filter_test, filter_value, filter_missing)


FilterFields = Annotated[FilterForm, Depends(get_filter_form)]


def filter_context(
    db: Connection, account_id: int, form: FilterForm, base_id: int = 0
) -> dict[str, Any]:
    """Return what filter_fields.html shows: the filled rows, and a few empty ones."""
    rows = [row for row in zip(form.labels, form.tests, form.values, strict=False) if any(row[::2])]
    choices = label_choices(db, account_id, base_id)
    return {
        "filter_rows": (rows + [("", "=", "")] * _EMPTY)[: max(MAX_CONDITIONS, len(rows))],
        "filter_used": bool(rows),
        "filter_missing": form.missing,
        "filter_tests": TESTS,
        "filter_labels": list(choices),
        "filter_values": sorted({value for values in choices.values() for value in values}),
    }
