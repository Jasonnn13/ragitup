import pytest

from ragitup.knowledge.chunking import split_general, split_questions

ENDS = ["\n", ".", "?", "!", ";"]


def words(text: str) -> list[str]:
    return text.split()


def test_short_text_stays_whole() -> None:
    assert split_general("One. Two.\nThree.", 50, 10, ENDS) == ["One. Two.\nThree."]


def test_chunks_respect_the_size_and_lose_nothing() -> None:
    text = " ".join(f"Sentence number {n} ends here." for n in range(200))
    chunks = split_general(text, 50, 0, ENDS)
    assert all(len(chunk) <= 200 for chunk in chunks)
    assert all(chunk.endswith(".") for chunk in chunks)
    assert words(" ".join(chunks)) == words(text)


def test_overlap_repeats_the_end_of_the_previous_chunk() -> None:
    text = " ".join(f"Sentence number {n} ends here." for n in range(200))
    chunks = split_general(text, 50, 25, ENDS)
    assert all(len(chunk) <= 200 for chunk in chunks)
    for before, after in zip(chunks, chunks[1:], strict=False):
        assert after[:20] in before[-50:]


@pytest.mark.parametrize("text", ["x" * 1000, "word " * 200])
def test_text_without_a_place_to_split_is_still_cut(text: str) -> None:
    chunks = split_general(text, 50, 10, ENDS)
    assert all(0 < len(chunk) <= 200 for chunk in chunks)
    assert len(chunks) >= 5


def test_punctuation_inside_a_word_does_not_split() -> None:
    chunks = split_general("Version 3.5 is out. " * 30, 50, 0, ENDS)
    assert all(chunk.startswith("Version") and chunk.endswith("out.") for chunk in chunks)


def test_blank_text_gives_no_chunks() -> None:
    assert split_general(" \n\n ", 50, 10, ENDS) == []


def test_questions_with_labels() -> None:
    text = "Help page\nQ: How long?\nA: Two days.\nMaybe three.\n\nquestion: Where?\nAnswer: Here."
    assert split_questions(text) == [
        "Question: How long?\nAnswer: Two days.\nMaybe three.",
        "Question: Where?\nAnswer: Here.",
    ]


def test_questions_in_a_table() -> None:
    assert split_questions("How long?\tTwo days.\nWhere?\t\nWho?\tAda") == [
        "Question: How long?\nAnswer: Two days.",
        "Question: Who?\nAnswer: Ada",
    ]


def test_question_without_an_answer_is_left_out() -> None:
    assert split_questions("Q: Anyone?\nQ: Where?\nA: Here.") == ["Question: Where?\nAnswer: Here."]
