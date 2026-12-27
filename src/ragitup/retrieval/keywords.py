"""Keyword score: the share of a question's important words found in a passage."""

import re

_STOPWORDS = frozenset(
    "a an and any are as at be been but by can could did do does for from get had has have how i"  # noqa: SIM905
    " if in into is it its me my no not of on or our should so than that the their them then there"
    " these they this to us was we were what when where which who whom why will with would you your"
    " s t".split()
)


def important_words(text: str) -> set[str]:
    return {_stem(word) for word in re.findall(r"\w+", text.lower()) if word not in _STOPWORDS}


def keyword_score(question_words: set[str], text: str) -> float:
    return len(question_words & important_words(text)) / len(question_words)


def word_starts(words: set[str]) -> list[str]:
    """Return the part of each word that every form of it begins with, longest first."""
    starts = {word[:-1] if len(word) > 2 and word.endswith("i") else word for word in words}
    return sorted(starts, key=lambda start: (-len(start), start))


def _stem(word: str) -> str:
    """Cut common English endings, so "policies" and "policy" match. Deliberately simple."""
    for ending in ("ing", "ed", "es", "s", "e"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            word = word[: -len(ending)]
            break
    return word[:-1] + "i" if word.endswith("y") and len(word) > 2 else word
