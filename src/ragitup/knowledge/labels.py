"""Labels that a knowledge base gives its files, such as "Department" or "Valid until"."""

import re
from collections.abc import Mapping
from datetime import date

from psycopg.errors import UniqueViolation

from ragitup.db import Connection, Row
from ragitup.forms import FormError, is_taken, valid_name, valid_text
from ragitup.knowledge import label_store as store
from ragitup.knowledge.chunking import MAX_NAME

KINDS = {
    "choice": "One of a list",
    "text": "Text",
    "date": "Date",
    "number": "Number",
}
MAX_LABELS = 20
MAX_OPTIONS = 100
MAX_VALUE = 200
NAME_TAKEN = "There is already a label with this name."
_NUMBER = re.compile(r"(-?)0*([0-9]{1,15})(?:\.([0-9]{1,6}))?")
_DATE = re.compile(r"\d{4}-\d\d-\d\d")


def save_label(
    db: Connection,
    knowledge_base_id: int,
    known: Row | None,
    name: str,
    kind: str,
    options: str,
    description: str,
    written: str,
    from_column: str = "",
    searched: str = "",
) -> None:
    """Add a label, or change a known one."""
    labels = store.list_labels(db, knowledge_base_id)
    if known is None and len(labels) >= MAX_LABELS:
        raise FormError(f"A knowledge base can have at most {MAX_LABELS} labels.")
    kind = known["kind"] if known else kind
    if kind not in KINDS:
        raise FormError("Choose what the label contains.")
    name = " ".join(valid_name(name).split())
    # The address of a filtered list has both in one part, as "Department=HR".
    if "=" in name:
        raise FormError("The name of a label cannot contain “=”.")
    if is_taken(name, labels, known["id"] if known else None):
        raise FormError(NAME_TAKEN)
    chosen = _valid_options(options) if kind == "choice" else []
    if known and kind == "choice":
        for value, files in store.used_values(db, known["id"]).items():
            if value not in chosen:
                count = "1 file still has" if files == 1 else f"{files:,} files still have"
                raise FormError(f"{count} the value “{value}”. Give them another one first.")
    from_column = " ".join(valid_text("Column", from_column, MAX_NAME).split())
    label = {
        "id": known["id"] if known else None,
        "knowledge_base_id": knowledge_base_id,
        "name": name,
        "kind": kind,
        "options": "\n".join(chosen),
        "description": valid_text("Description", description, 500),
        "written": bool(written),
        "from_column": from_column,
        "searched": bool(searched) or not from_column,
    }
    try:
        store.save_label(db, label)
    except UniqueViolation as error:  # Someone else added it a moment ago.
        raise FormError(NAME_TAKEN) from error


def read_values(labels: list[Row], fields: Mapping[str, object]) -> dict[int, str]:
    """Return the values from a form, whose fields are named "label-<ID>"."""
    names = {label["id"]: f"label-{label['id']}" for label in labels}
    return {
        label["id"]: valid_value(label, str(fields[names[label["id"]]]))
        for label in labels
        if names[label["id"]] in fields
    }


def change_values(db: Connection, document_id: int, values: dict[int, str]) -> None:
    """Save the values that are different now. The others still count as the answer model's."""
    known = {label_id: row["value"] for label_id, row in store.list_values(db, document_id).items()}
    changed = {key: value for key, value in values.items() if value != known.get(key, "")}
    store.set_values(db, [document_id], changed)


def valid_value(label: Row, text: str) -> str:
    """Return a value in the form in which it is saved. An empty text removes the value."""
    text = " ".join(text.replace("\0", "").split())
    if not text:
        return ""
    if label["kind"] == "choice":
        options: list[str] = label["options"].splitlines()
        for option in options:
            if option.lower() == text.lower():
                return option
        raise FormError(f"{label['name']}: choose one of the list.")
    if label["kind"] == "date":
        try:
            if _DATE.fullmatch(text):
                return date.fromisoformat(text).isoformat()
        except ValueError:
            pass
        raise FormError(f"{label['name']}: enter a date like 2026-12-31.")
    if label["kind"] == "number":
        found = _NUMBER.fullmatch(text)
        if found is None:
            raise FormError(f"{label['name']}: enter a number like 1200 or 7.5.")
        sign, whole, part = found[1], found[2], (found[3] or "").rstrip("0")
        number = f"{whole}.{part}" if part else whole
        return number if number == "0" else sign + number
    if len(text) > MAX_VALUE:
        raise FormError(f"{label['name']} can have at most {MAX_VALUE} characters.")
    return text


def _valid_options(text: str) -> list[str]:
    options: dict[str, str] = {}
    for line in text.splitlines():
        if option := " ".join(line.split()):
            options.setdefault(option.lower(), option)
    if not options or len(options) > MAX_OPTIONS:
        raise FormError(f"Enter 1 to {MAX_OPTIONS} choices, each on its own line.")
    if any(len(option) > MAX_VALUE for option in options.values()):
        raise FormError(f"A choice can have at most {MAX_VALUE} characters.")
    return list(options.values())
