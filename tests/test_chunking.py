import time

import pytest

from ragitup.knowledge import parsing
from ragitup.knowledge.chunking import split_general, split_pages, split_questions, split_rows
from ragitup.knowledge.parsing import Block, UnreadableFile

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


def row(*cells: str, table: int = 1) -> Block:
    return Block("\t".join(cells) + "\n", table=table)


def test_each_table_row_keeps_the_column_names() -> None:
    blocks = [
        Block("Limits for travel.\n"),
        row("City", "Hotel", ""),
        row("Bonn", "120", "by train"),
        row("Oslo", "", ""),
        row("One row only", table=2),
    ]
    assert split_rows(blocks, 50, 0, ENDS) == [
        "Limits for travel.",
        "City: Bonn\nHotel: 120\nby train",
        "City: Oslo",
        "One row only",
    ]
    assert split_rows([Block("No table.\n")], 50, 0, ENDS) is None


def test_name_of_a_merged_cell_covers_its_columns() -> None:
    names = Block("", table=1, row=((0, "City"), (1, "Limits")))
    values = Block("", table=1, row=((0, "Bonn"), (1, "120"), (2, "30")))
    assert split_rows([names, values], 50, 0, ENDS) == ["City: Bonn\nLimits: 120\nLimits: 30"]


def test_column_names_cannot_multiply_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    [named] = split_rows([row("N" * 1000), row("x")], 50, 0, ENDS) or []
    assert len(named) < 150
    monkeypatch.setattr(parsing, "MAX_CHARACTERS", 5_000)
    many_rows = [row("N" * 100)] + [row("x")] * 100
    one_wide_row = [row(*["N" * 100] * 100), row(*["x"] * 100)]
    for table in (many_rows, one_wide_row):
        with pytest.raises(UnreadableFile, match="too long"):
            split_rows(table, 50, 0, ENDS)


def test_wide_and_long_table_is_split_quickly() -> None:
    names = row(*["N"] * 20_000)
    started = time.monotonic()
    split_rows([names, row(*["x"] * 20_000)] + [row("x")] * 20_000, 50, 0, ENDS)
    assert time.monotonic() - started < 2


def test_each_page_with_text_is_one_passage() -> None:
    blocks = [Block("Title\n", 1), Block("Plan\n", 1), Block("\n", 2), Block("End\n", 3)]
    assert split_pages(blocks) == ["Title\nPlan", "End"]
