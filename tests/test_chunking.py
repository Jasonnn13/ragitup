import time

import pytest

from ragitup.knowledge import parsing
from ragitup.knowledge.chunking import (
    Rules,
    split_general,
    split_pages,
    split_questions,
    split_rows,
    split_text,
)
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


def texts(rows: list[tuple[str, dict[str, str]]] | None) -> list[str]:
    return [text for text, _ in rows or []]


def test_each_table_row_keeps_the_column_names() -> None:
    blocks = [
        Block("Limits for travel.\n"),
        row("City", "Hotel", ""),
        row("Bonn", "120", "by train"),
        row("Oslo", "", ""),
        row("One row only", table=2),
    ]
    assert texts(split_rows(blocks, Rules(50, 0, ENDS))) == [
        "Limits for travel.",
        "City: Bonn\nHotel: 120\nby train",
        "City: Oslo",
        "One row only",
    ]
    assert split_rows([Block("No table.\n")], Rules(50, 0, ENDS)) is None


def test_name_of_a_merged_cell_covers_its_columns() -> None:
    names = Block("", table=1, row=((0, "City"), (1, "Limits")))
    values = Block("", table=1, row=((0, "Bonn"), (1, "120"), (2, "30")))
    assert texts(split_rows([names, values], Rules(50, 0, ENDS))) == [
        "City: Bonn\nLimits: 120\nLimits: 30"
    ]


def test_name_of_the_sheet_is_on_each_row() -> None:
    blocks = [
        Block("May\n", heading=True, level=1, sheet="May"),
        Block("City\tHotel\n", table=1, sheet="May"),
        Block("Bonn\t120\n", table=1, sheet="May"),
    ]
    assert texts(split_rows(blocks, Rules(50, 0, ENDS))) == ["Sheet: May\nCity: Bonn\nHotel: 120"]


def test_cells_of_columns_come_with_their_row() -> None:
    blocks = [
        Block("Prices\n"),
        row("City", " Price  per night", "Note"),
        row("Bonn", "120", "quiet"),
        row("Oslo"),
        row("", "90"),
        row("City", "Code", table=2),
        row("Rome", "R", table=2),
    ]
    rules = Rules(50, 0, ENDS)
    assert split_rows(blocks, rules, {"price per night", "city"}, {"price per night"}) == [
        ("Prices", {}),
        ("City: Bonn\nNote: quiet", {"city": "Bonn", "price per night": "120"}),
        ("City: Oslo", {"city": "Oslo", "price per night": ""}),
        ("", {"city": "", "price per night": "90"}),
        ("City: Rome\nCode: R", {"city": "Rome"}),
    ]


def test_column_names_cannot_multiply_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    [named] = texts(split_rows([row("N" * 1000), row("x")], Rules(50, 0, ENDS)))
    assert len(named) < 150
    monkeypatch.setattr(parsing, "MAX_CHARACTERS", 5_000)
    many_rows = [row("N" * 100)] + [row("x")] * 100
    one_wide_row = [row(*["N" * 100] * 100), row(*["x"] * 100)]
    for table in (many_rows, one_wide_row):
        with pytest.raises(UnreadableFile, match="too long"):
            split_rows(table, Rules(50, 0, ENDS))


def test_text_around_tables_cannot_multiply_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parsing, "MAX_CHARACTERS", 5_000)
    tables = [Block("x\n", table=number) for number in range(1, 200)]
    blocks = [Block("Rules for everyone. " * 20 + "\n"), *tables]
    with pytest.raises(UnreadableFile, match="too long"):
        split_text(blocks, Rules(100, 0, ENDS, True, 50))


def test_wide_and_long_table_is_split_quickly() -> None:
    names = row(*["N"] * 20_000)
    started = time.monotonic()
    split_rows([names, row(*["x"] * 20_000)] + [row("x")] * 20_000, Rules(50, 0, ENDS))
    assert time.monotonic() - started < 2


def test_long_table_gets_passages_of_its_own() -> None:
    before = "The company pays for hotels up to a limit that depends on the city. " * 5
    after = "Ask the travel desk before you book a room that costs more than this. " * 5
    table = [row("City", "Limit"), *(row(f"City number {n}", f"{n} euros") for n in range(30))]
    blocks = [Block(before + "\n"), *table, Block(after + "\n")]
    found = split_text(blocks, Rules(100, 0, ENDS, tables_apart=True, table_context=20))
    assert all(len(passage) <= 400 for passage in found)
    with_table = [passage for passage in found if "City number" in passage]
    assert len(with_table) > 2
    assert len(found) > len(with_table)
    for passage in with_table:
        assert "depends on the city.\nCity\tLimit\nCity number" in passage
        assert passage.splitlines()[-1].startswith("Ask the travel desk before")
    joined = "\n".join(with_table)
    assert all(f"City number {n}\t{n} euros" in joined for n in range(30))
    # In the order of the file.
    kinds = ["table" if passage in with_table else passage[:3] for passage in found]
    assert kinds.index("table") < kinds.index("Ask")


def test_short_table_stays_with_its_text() -> None:
    blocks = [Block("Limits:\n"), row("City", "Limit"), row("Bonn", "120"), Block("Ask us.\n")]
    found = split_text(blocks, Rules(100, 0, ENDS, tables_apart=True, table_context=20))
    assert found == ["Limits:\nCity\tLimit\nBonn\t120\nAsk us."]


def test_very_long_row_and_names_are_cut() -> None:
    blocks = [row("Name " * 200), row("word " * 300)]
    found = split_text(blocks, Rules(50, 0, ENDS, tables_apart=True))
    assert all(len(passage) <= 200 for passage in found)
    assert sum(passage.count("word") for passage in found) == 300


def test_many_tables_are_split_quickly() -> None:
    blocks = []
    for n in range(20_000):
        blocks += [Block("Some words before the table.\n"), row("a", "b", table=n + 1)]
    started = time.monotonic()
    found = split_text(blocks, Rules(50, 0, ENDS, tables_apart=True, table_context=10))
    assert time.monotonic() - started < 5
    assert len(found) > 20_000


def test_each_page_with_text_is_one_passage() -> None:
    blocks = [Block("Title\n", 1), Block("Plan\n", 1), Block("\n", 2), Block("End\n", 3)]
    assert split_pages(blocks) == ["Title\nPlan", "End"]
