"""Gives each row of a table the labels that take their value from a column."""

import re
from collections import Counter
from collections.abc import Iterable
from decimal import Decimal
from itertools import groupby

from ragitup.db import Row
from ragitup.forms import FormError
from ragitup.knowledge.chunking import MAX_NAME, Rules, column_key, split_rows
from ragitup.knowledge.labels import valid_value
from ragitup.knowledge.parsing import Block, UnreadableFile

MAX_COLUMNS = 200

_NUMBER = re.compile(r"(-?)[$€£]?\s?([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(\.[0-9]+)?\s?[%€]?")
_TIME = re.compile(r"(\d{4}-\d\d-\d\d)[ T]\d\d:\d\d.*")


def column_names(blocks: Iterable[Block]) -> list[str]:
    """Return the names of the columns in all tables. A table with only one row has none."""
    names: dict[str, str] = {}
    for table, rows in groupby(blocks, key=lambda block: block.table):
        first, *others = rows
        if table and others:
            for _, text in first.cells:
                if name := column_key(text):
                    names.setdefault(name, " ".join(text.split())[:MAX_NAME])
    return list(names.values())[:MAX_COLUMNS]


def split_table(
    blocks: list[Block], rules: Rules, labels: list[Row]
) -> tuple[list[tuple[str, dict[int, str]]], str | None] | None:
    """Return the passages with their labels, and a note for people. None if there is no table."""
    keys = {label["id"]: column_key(label["from_column"]) for label in labels}
    unsearched = {keys[label["id"]] for label in labels if not label["searched"]} - {""}
    rows = split_rows(blocks, rules, set(keys.values()) - {""}, unsearched)
    if not rows:
        return None
    kept = []
    unfit: Counter[str] = Counter()
    for text, cells in rows:
        values = {}
        for label in labels:
            if (cell := cells.get(keys[label["id"]])) is not None:
                values[label["id"]] = value = _fitting(label, cell)
                unfit[label["name"]] += bool(cell and not value)
        if text:
            kept.append((text, values))
    lost = len(rows) - len(kept)
    if lost and not kept:
        raise UnreadableFile("No column with text is searched. Turn it on for one of the labels.")
    notes = []
    if found := [f"“{name}” ({count:,})" for name, count in unfit.items() if count]:
        notes.append(
            f"Some rows have no value for a label, because their cell does not fit:"
            f" {', '.join(found)}."
        )
    if lost:
        rows_have = "1 row has" if lost == 1 else f"{lost:,} rows have"
        notes.append(f"{rows_have} no text in a searched column, so search cannot find them.")
    return kept, " ".join(notes) or None


def _fitting(label: Row, cell: str) -> str:
    """Return the value of a cell as the label saves it, or nothing if it is of another kind."""
    if label["kind"] == "number" and (found := _NUMBER.fullmatch(cell)):
        # Labels have up to 6 decimals, but a calculated cell can have more.
        number = Decimal(found[1] + found[2].replace(",", "") + (found[3] or ""))
        cell = f"{number:.6f}"
    elif label["kind"] == "date" and (found := _TIME.fullmatch(cell)):
        cell = found[1]
    try:
        return valid_value(label, cell)
    except FormError:
        return ""
