import io
import time
import tracemalloc
from pathlib import Path

import docx
import pytest
from docx.enum.style import WD_STYLE_TYPE

from ragitup.knowledge.cleaning import without_contents, without_page_edges
from ragitup.knowledge.parsing import Block, read_blocks


def pages(*texts: str, first: int = 1) -> list[Block]:
    return [
        Block(line, number)
        for number, text in enumerate(texts, first)
        for line in text.splitlines(keepends=True)
    ]


def text_of(blocks: list[Block]) -> list[str]:
    return [block.text.strip() for block in blocks if block.text.strip()]


def test_repeated_headers_and_page_numbers_are_left_out() -> None:
    blocks = pages(
        *[f"Staff handbook\n\nText of page {word}.\nMore on {word}.\n\nPage {n} of 4\n{n + 10}\n"
          for n, word in enumerate(["one", "two", "three", "four"], 1)]
    )  # fmt: skip
    assert text_of(without_page_edges(blocks)) == [
        "Staff handbook",  # The first copy stays.
        *("Text of page one.", "More on one."),
        *("Text of page two.", "More on two."),
        *("Text of page three.", "More on three."),
        *("Text of page four.", "More on four."),
    ]


def test_left_and_right_pages_can_have_other_headers() -> None:
    blocks = pages(*[f"{'Part A' if n % 2 else 'Rules'}\nText {'x' * n}.\n" for n in range(1, 7)])
    assert text_of(without_page_edges(blocks))[:4] == ["Part A", "Text x.", "Rules", "Text xx."]
    assert len(text_of(without_page_edges(blocks))) == 8


@pytest.mark.parametrize(
    "texts",
    [
        # Only two pages.
        ["Title\nOne.\n", "Title\nTwo.\n"],
        # Rows of a table that look alike.
        ["Bonn 120\nA\nB\nC\nD\nE\n", "Bonn 95\nF\nG\nH\nI\nJ\n", "Bonn 310\nK\nL\nM\nN\nO\n"],
        # The same line, but not at the edge.
        ["a\nb\nc\nSame\nd\ne\nf\n", "g\nh\ni\nSame\nj\nk\nl\n", "m\nn\no\nSame\np\nq\nr\n"],
        # Far apart.
        ["Note\nA\n", *[f"{c}\n" for c in "BCDEFGH"], "Note\nI\n", *"JKLMNOP", "Note\nQ\n"],
    ],
)
def test_other_lines_stay(texts: list[str]) -> None:
    blocks = pages(*texts)
    assert without_page_edges(blocks) == blocks


def test_file_is_never_left_without_text() -> None:
    blocks = pages("1\n", "2\n", "3\n")
    assert without_page_edges(blocks) == blocks


@pytest.mark.parametrize(
    "contents",
    [
        "Contents\n1 Leave ........ 3\n2 Pay ........ 5\n3 Travel ........ 5\n",
        "Table of Contents\n\nLeave 3\nPay and other things that need\na second line 5\nTravel 9\n",
        "a . . . . . 1\nb . . . . . 2\nc . . . . . 2\nd . . . . . 7\ne . . . . . 9\n",
    ],
)
def test_table_of_contents_is_left_out(contents: str) -> None:
    blocks = pages(f"Handbook\n{contents}Leave\nYou have 25 days.\nAsk early.\n")
    assert text_of(without_contents(blocks)) == [
        *("Handbook", "Leave", "You have 25 days.", "Ask early.")
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Coffee ........ 3\nTea ........ 2\nCake ........ 4\nJuice ........ 3\nWater ........ 1\n",
        "Contents\nThe box has a cable.\nIt also has a plug.\n",
        "In 2023\nwe sold 5\nand then 9\nand then 12\n",
    ],
)
def test_other_lists_stay(text: str) -> None:
    assert without_contents(pages(text)) == pages(text)


def test_lines_full_of_numbers_use_little_memory() -> None:
    line = "1 " * 100 + "\n"
    blocks = [Block(line, page) for page in range(1, 1001) for _ in range(6)]
    tracemalloc.start()
    without_page_edges(blocks)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 30 * 1024 * 1024


def test_many_empty_lines_take_little_time() -> None:
    blocks = [Block("Leave\n"), *[Block("\n")] * 200_000, Block("You have 25 days.\n")]
    start = time.perf_counter()
    assert without_contents(blocks) == blocks
    assert time.perf_counter() - start < 10


def test_table_of_contents_in_word_and_from_the_layout(tmp_path: Path) -> None:
    document = docx.Document()
    document.styles.add_style("toc 1", WD_STYLE_TYPE.PARAGRAPH)
    document.add_paragraph("In this file", "TOC Heading")
    document.add_paragraph("Leave\t2", "toc 1")
    document.add_heading("Leave", 1)
    buffer = io.BytesIO()
    document.save(buffer)
    path = tmp_path / "file"
    path.write_bytes(buffer.getvalue())
    assert text_of(without_contents(read_blocks(path, "docx"))) == ["Leave"]
    rows = [Block("Leave\t2\n", 1, table=1, contents=True)]
    found = without_contents([Block("Contents\n", 1), *rows, Block("Leave\n", 2)])
    assert text_of(found) == ["Leave"]
