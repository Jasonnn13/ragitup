"""Chooses which part of a cited passage a reader sees first."""

import re

from ragitup.assistants.prompts import split_citations
from ragitup.retrieval.keywords import important_words

_SENTENCE = re.compile(r"[^\n]+?(?:[.!?](?=\s)|$)", re.MULTILINE)
MAX_QUOTE = 200


def quote(passage: str, answer: str, number: int) -> str:
    """Return the passage from the sentence that has the most words of what cites it."""
    words: set[str] = set()
    said = ""
    for part in split_citations(answer):
        if isinstance(part, str):
            said = part if part.strip() else said  # In "text [1][2]", both cite the same text.
        elif part == number:
            words |= important_words(said)
    starts = {match.start(): match[0] for match in _SENTENCE.finditer(passage)}
    # The first of several equally good ones, also if none has any of the words.
    best = max(starts, key=lambda start: len(words & important_words(starts[start])), default=0)
    text = " ".join(passage[best:].split())
    return text if len(text) <= MAX_QUOTE else text[:MAX_QUOTE].rsplit(" ", 1)[0] + "…"
