"""Checks for form fields that several features share."""

MAX_NAME = 100


class FormError(Exception):
    """A problem the person filling in the form can fix. The message is shown on the page."""


def valid_name(name: str) -> str:
    name = name.strip()
    if not name or len(name) > MAX_NAME:
        raise FormError(f"Enter a name of 1 to {MAX_NAME} characters.")
    return name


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
