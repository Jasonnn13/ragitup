"""Searches the knowledge several times for a question that one search cannot answer."""

from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, replace
from textwrap import shorten

from ragitup.assistants import prompts
from ragitup.db import Row
from ragitup.providers.models import Models
from ragitup.retrieval.search import Search

MAX_SHOWN = 200


@dataclass(frozen=True)
class Searching:
    """Tells the person who waits which search is running."""

    text: str


def search_thoroughly(
    find: Callable[[str], Search],
    models: Models,
    model: str,
    assistant: Row,
    question: str,
    others: Sequence[tuple[str, str]],
) -> Generator[Searching, None, list[Search]]:
    """Search for a question, then for what the answer model still misses. Return the searches.

    Find searches only the assistant's knowledge. The model chooses the words, but not the place.
    Others are passages from elsewhere, each with the name of its file.
    """
    limit = assistant["max_searches"]
    asked: list[str] = []
    searches: list[Search] = []
    known: dict[int, tuple[str, str]] = {}
    waiting = [question]
    while waiting:
        for text in waiting:
            asked.append(text)
            shown = shorten(text, MAX_SHOWN, placeholder="…")
            yield Searching(f"Search {len(asked)} of at most {limit}: {shown}")
            found = find(text)
            new = [item for item in found.passages if item.chunk_id not in known]
            if new and assistant["filter_model"]:
                request = prompts.filter_messages(
                    question, text, [(item.document_name, item.text) for item in new]
                )
                reply = "".join(models.chat(assistant["filter_model"], request, {"temperature": 0}))
                helpful = prompts.read_filter(reply, len(new))
                left_out = [item for n, item in enumerate(new, 1) if n not in helpful]
                found = replace(found, left_out=frozenset(item.point_id for item in left_out))
                new = [item for item in new if item not in left_out]
            known |= {item.chunk_id: (item.document_name, item.text) for item in new}
            searches.append(found)
        left = limit - len(asked)
        if left <= 0:
            break
        request = prompts.plan_messages(
            question, asked, [*known.values(), *others], left, assistant["thorough_prompt"]
        )
        reply = "".join(models.chat(model, request, {"temperature": 0}))
        waiting = prompts.read_searches(reply, asked)[:left]
    return searches
