"""Checks for form fields that several features share."""

import re
from collections.abc import Iterable

from ragitup.db import Row

MAX_NAME = 100
_LANGUAGE = re.compile(r"[^\W\d_](?:[^\W\d_]|[ ()-]){1,39}")


class FormError(Exception):
    """A problem the person filling in the form can fix. The message is shown on the page."""


class ChangedMeanwhile(FormError):
    """Saving would replace settings that the person filling in the form has not seen."""

    def __init__(self) -> None:
        super().__init__(
            "These settings were changed after you opened this page. To see them, open the page in"
            " another tab. To replace them with what is here, save again."
        )


def valid_name(name: str) -> str:
    # Names that differ only in their spaces look the same on a page.
    name = " ".join(name.split())
    if not name or len(name) > MAX_NAME:
        raise FormError(f"Enter a name of 1 to {MAX_NAME} characters.")
    return name


def is_taken(name: str, others: Iterable[Row], own_id: int | None = None) -> bool:
    """Tell whether something else that this person can open has the same name."""
    return any(other["name"].lower() == name.lower() and other["id"] != own_id for other in others)


def valid_text(label: str, text: str, limit: int) -> str:
    text = text.replace("\r\n", "\n").strip()
    if len(text) > limit:
        raise FormError(f"{label} can have at most {limit:,} characters.")
    return text


def valid_languages(text: str, limit: int) -> str:
    """Check languages, because their names become part of a request to a model."""
    names = list(dict.fromkeys(" ".join(name.split()) for name in text.split(",") if name.strip()))
    if len(names) > limit or not all(_LANGUAGE.fullmatch(name) for name in names):
        raise FormError(
            "Enter one language, like English."
            if limit == 1
            else f"Enter up to {limit} languages, separated by commas, like English, German."
        )
    return ", ".join(names)


def optional_decimal(label: str, text: str, low: float, high: float) -> float | None:
    if not text.strip():
        return None
    try:
        number = float(text)
    except ValueError:
        number = low - 1
    # Also refuses "nan", which is neither above nor below anything.
    if not low <= number <= high:
        raise FormError(f"{label} must be a number from {low:g} to {high:g}, or empty.")
    return number


def whole_number(label: str, text: str, low: int, high: int) -> int:
    try:
        number = int(text)
    except ValueError:
        number = low - 1
    if not low <= number <= high:
        raise FormError(f"{label} must be a whole number from {low} to {high}.")
    return number
