import pytest

from ragitup.assistants.prompts import split_citations
from ragitup.assistants.quoting import MAX_QUOTE, quote

PASSAGE = """Sick leave
Tell your manager before 9 in the morning. From the fourth day, send a note.
Sick days during a vacation do not count as vacation days."""


@pytest.mark.parametrize(
    ("answer", "start"),
    [
        ("No, sick days are not vacation days [1].", "Sick days during a vacation"),
        ("Send a note [2]. Tell your manager early [1].", "Tell your manager"),
        ("Send a note from the fourth day [2][1].", "From the fourth day"),
        ("Yes [1].", "Sick leave Tell"),
        ("Nothing cites it.", "Sick leave Tell"),
    ],
)
def test_quote_starts_with_the_sentence_that_was_used(answer: str, start: str) -> None:
    assert quote(PASSAGE, answer, 1).startswith(start)


def test_long_passage_is_cut_between_words() -> None:
    text = quote("word " * 100, "A word [1].", 1)
    assert text.endswith("word…")
    assert len(text) <= MAX_QUOTE + 1
    assert quote("", "A word [1].", 1) == ""


def test_number_stays_with_the_word_before_it() -> None:
    assert split_citations("Yes [1] [2]. No") == ["Yes", 1, "", 2, ". No"]
