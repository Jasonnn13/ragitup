"""Finds out at which step the text that should have been the answer got lost."""

from dataclasses import dataclass, field

from ragitup.db import Connection, Row
from ragitup.explaining import store
from ragitup.forms import FormError
from ragitup.retrieval.filters import Condition, failing, read_filter, row_value
from ragitup.retrieval.keywords import important_words, keyword_score, word_starts
from ragitup.testing.service import MAX_EXPECTED

STEPS = (
    "The text is in the assistant's knowledge",
    "The search found it",
    "It scored high enough",
    "The answer model used it",
)
MISSING, NOT_FOUND, LOW_SCORE, IGNORED = 1, 2, 3, 4

# A passage must contain at least this share of the expected answer's important words.
ENOUGH_WORDS = 0.5
CHOICES = 5
# The database compares only the longest words and does not know where a word starts, so it
# returns more passages than needed.
SEARCHED_WORDS = 30
SIMILAR = 200
# The highest values that the settings allow.
MAX_COMPARED = 256
MAX_RETURNED = 50


@dataclass(frozen=True)
class Fix:
    text: str
    label: str = ""
    url: str = ""


@dataclass(frozen=True)
class Explanation:
    # The number of the first step that went wrong.
    failed: int
    reason: str
    fixes: list[Fix]
    # What should have been the answer, and other passages it could be.
    passage: Row | None = None
    others: list[Row] = field(default_factory=list)


@dataclass(frozen=True)
class Place:
    """Where a passage ended up in a search."""

    search: Row
    point_id: str
    position: int
    score: float
    keyword_score: float
    meaning_score: float

    @property
    def good(self) -> bool:
        search = self.search
        return bool(self.score >= search["threshold"] and self.position <= search["top_n"])

    @property
    def left_out(self) -> bool:
        """Whether a model decided that the passage does not help."""
        return self.point_id in set(self.search["left_out"])


def explain(
    db: Connection,
    account: Row,
    assistant: Row,
    searches: list[Row],
    expected: str,
    document_name: str = "",
    chosen: int | None = None,
) -> Explanation:
    """Compare what the answer should have said with what its searches did."""
    if not expected.strip() or len(expected) > MAX_EXPECTED:
        raise FormError(
            f"Enter what the answer should have said, in 1 to {MAX_EXPECTED:,} characters."
        )
    words = important_words(expected)
    if not words:
        raise FormError("Use a few more words, so that the right passage can be found.")
    places = _best_places(searches)
    asked = important_words(searches[0]["question"])
    passages = _expected_passages(db, account, assistant, asked, words, document_name, places)
    if not passages:
        return _nowhere(db, assistant)
    passage = next((item for item in passages if item["id"] == chosen), passages[0])
    place = places.get(passage["point_id"])
    blocked = _blocked(db, searches[-1], passage)
    if place is None and blocked and passage["assigned"] and passage["file_enabled"]:
        allowed = not _blocked(db, assistant, passage)
        value = row_value(db, passage["id"], blocked[0].label)
        failed, reason, fixes = _outside_filter(assistant, passage, blocked[0], value, allowed)
    else:
        failed, reason, fixes = _follow(assistant, searches, passage, place)
    others = [item for item in passages if item is not passage]
    return Explanation(failed, reason, fixes, passage, others)


def _best_places(searches: list[Row]) -> dict[str, Place]:
    """Return where each passage came furthest, by its point ID."""
    places: dict[str, Place] = {}
    for search in searches:
        for position, (point_id, *scores) in enumerate(search["compared"], 1):
            place = Place(search, point_id, position, *scores)
            if point_id not in places or _progress(place) > _progress(places[point_id]):
                places[point_id] = place
    return places


def _progress(place: Place) -> tuple[bool, bool, float]:
    return place.good, not place.left_out, place.score


def _expected_passages(
    db: Connection,
    account: Row,
    assistant: Row,
    asked: set[str],
    words: set[str],
    document_name: str,
    places: dict[str, Place],
) -> list[Row]:
    """Return the passages that most likely contain the expected answer, best first."""
    similar = store.find_similar(
        db,
        account["id"],
        assistant["id"],
        word_starts(words)[:SEARCHED_WORDS],
        word_starts(asked)[:SEARCHED_WORDS],
        document_name,
        SIMILAR,
    )

    def rank(passage: Row) -> tuple[bool, float, float, float]:
        place = places.get(passage["point_id"])
        return (
            passage["document_name"] != document_name,
            -keyword_score(words, passage["text"]),
            -keyword_score(asked, passage["text"]) if asked else 0,
            # The same text can be in two files. The one that came further explains more.
            place.position if place else float("inf"),
        )

    enough = [item for item in similar if keyword_score(words, item["text"]) >= ENOUGH_WORDS]
    return sorted(enough, key=rank)[:CHOICES]


def _nowhere(db: Connection, assistant: Row) -> Explanation:
    fixes = [
        Fix("Add a file or a passage with this text.", "Open Knowledge", "/knowledge"),
        Fix("If you know that the text is there, describe the answer with the words used there."),
    ]
    for file in store.list_unread_files(db, assistant["id"], CHOICES):
        problem = file["error"] or "Its latest text is not processed yet."
        fixes.insert(0, Fix(f"{file['name']}: {problem}", "Open file", f"/documents/{file['id']}"))
    return Explanation(
        MISSING, "No passage in the knowledge bases you can open contains this answer.", fixes
    )


def _blocked(db: Connection, settings: Row, passage: Row) -> list[Condition]:
    """Return the conditions of a search or an assistant that a passage does not meet."""
    wanted = read_filter(settings["file_filter"], settings["filter_missing"])
    return failing(db, passage["id"], wanted)


def _outside_filter(
    assistant: Row, passage: Row, condition: Condition, value: str | None, allowed: bool
) -> tuple[int, str, list[Fix]]:
    """Return the same as _follow. The value is that of a table row, if it is one."""
    reason = (
        f"The assistant used only files where “{condition.shown}”."
        f" The file “{passage['document_name']}” is not one of them."
    )
    check = Fix(
        f"Check the label “{condition.label}” of the file.",
        "Open file",
        f"/documents/{passage['document_id']}",
    )
    if value is not None:
        has = f"has “{value}” there" if value else "has no value there"
        reason = (
            f"The assistant used only table rows where “{condition.shown}”."
            f" This row of “{passage['document_name']}” {has}."
        )
        check = Fix(f"Check “{condition.label}” of this row.", "Open passage", _url(passage))
    if allowed:
        return MISSING, reason, [_changed()]
    change = Fix("Change which files and rows it may use.", "Open Settings", _settings(assistant))
    return MISSING, reason, [check, change]


def _settings(assistant: Row) -> str:
    return f"/assistants/{assistant['id']}/settings"


def _follow(
    assistant: Row, searches: list[Row], passage: Row, place: Place | None
) -> tuple[int, str, list[Fix]]:
    """Return the step at which a passage got lost, the reason and what to do."""
    settings = _settings(assistant)
    edit = Fix("Write the text closer to the way people ask.", "Open passage", _url(passage))
    if place is None:
        if not passage["assigned"]:
            reason = (
                f"It is in the knowledge base “{passage['knowledge_base_name']}”,"
                " which this assistant does not use."
            )
            return MISSING, reason, [Fix("Assign the knowledge base.", "Open Settings", settings)]
        if not passage["file_enabled"]:
            reason = (
                f"The file “{passage['document_name']}” is turned off, so the search ignores it."
            )
            url = f"/documents/{passage['document_id']}"
            return MISSING, reason, [Fix("Turn it on.", "Open file", url)]
        if not passage["enabled"]:
            reason = "The passage is turned off, so the search ignores it."
            return MISSING, reason, [Fix("Turn it on.", "Open passage", _url(passage))]
        if passage["revision"] > searches[-1]["newest_revision"]:
            reason = "The passage was added or changed after this answer."
            return MISSING, reason, [Fix("Ask the question again.")]
        return NOT_FOUND, *_why_not_found(assistant, searches, passage, settings, edit)

    if place.good and place.left_out:
        reason = "The search found this passage, but the filter model left it out as not helpful."
        other = "Choose another filter model for thorough answers, or none."
        return IGNORED, reason, [Fix(other, "Open Settings", settings), edit]
    if place.good:
        search = place.search
        chosen = [item for item in search["compared"] if item[1] >= search["threshold"]]
        given = min(len(chosen), search["top_n"])
        # With several searches, the answer model got the passages of all of them.
        number = f" as number {place.position} of {given}" if len(searches) == 1 else ""
        reason = (
            f"The answer model was given this passage{number}, but its answer says something else."
        )
        fixes = [
            Fix(
                "Choose a stronger answer model, or say in the instructions what matters.",
                "Open Settings",
                settings,
            )
        ]
        if given > max(place.position, 3):
            fixes.append(
                Fix(
                    f"Lower “Passages to return” from {search['top_n']} towards"
                    f" {max(place.position, 3)}, so that this one stands out more.",
                    "Open Settings",
                    settings,
                )
            )
        fixes.append(
            Fix(
                "If the passage is hard to understand on its own, rewrite it.",
                "Open passage",
                _url(passage),
            )
        )
        return IGNORED, reason, fixes
    return LOW_SCORE, *_why_not_good(assistant, place, settings, edit)


def _why_not_found(
    assistant: Row, searches: list[Row], passage: Row, settings: str, edit: Fix
) -> tuple[str, list[Fix]]:
    compared, limit = min(len(item["compared"]) for item in searches), searches[0]["candidates"]
    passages = "passage" if compared == 1 else "passages"
    reason = f"The search compared {compared} {passages}, and this one was not among them."
    if len(searches) > 1:
        reason = f"None of the {len(searches)} searches found this passage."
    if compared < limit:
        # With room left, the search returns everything it has.
        again = "The search index does not have it. Process the file again."
        fixes = [Fix(again, "Open file", f"/documents/{passage['document_id']}")]
        if searches[0]["file_filter"]:
            text = "If the labels of the file were changed after this answer, ask again."
            fixes.insert(0, Fix(text))
        return reason, fixes
    if len(searches) > 1:
        text = "Say in the instructions for thorough answers what to search for."
        return reason, [Fix(text, "Open Settings", settings), edit]
    if assistant["candidates"] > limit:
        return reason, [_changed(), edit]
    if limit < MAX_COMPARED:
        more = min(4 * limit, MAX_COMPARED)
        text = f"Raise “Passages to compare” from {limit} to {more}."
        return reason, [Fix(text, "Open Settings", settings), edit]
    return reason, [edit]


def _why_not_good(assistant: Row, place: Place, settings: str, edit: Fix) -> tuple[str, list[Fix]]:
    search = place.search
    # Rounded down, so a score just below the limit does not look as if it had reached it.
    score, meaning, keywords = (
        int(value * 100) for value in (place.score, place.meaning_score, place.keyword_score)
    )
    scored = f"It scored {score}% (meaning {meaning}%, keywords {keywords}%)"
    lowest = round(search["threshold"] * 100)
    fixes = []
    if place.score < search["threshold"]:
        reason = f"{scored}, but the lowest score is {lowest}%."
        fixes.append(Fix(f"Lower “Lowest score” to {score}% or less.", "Open Settings", settings))
    else:
        reason = (
            f"{scored}. That is place {place.position},"
            f" but only the best {search['top_n']} are used."
        )
    if search["top_n"] < place.position <= MAX_RETURNED:
        text = f"Raise “Passages to return” from {search['top_n']} to {place.position}."
        fixes.append(Fix(text, "Open Settings", settings))
    if place.score * 100 >= assistant["threshold"] and place.position <= assistant["top_n"]:
        fixes = [_changed()]
    return reason, [*fixes, edit]


def _changed() -> Fix:
    return Fix("The settings have changed since this answer. Ask the question again.")


def _url(passage: Row) -> str:
    return f"/passages/{passage['id']}"
