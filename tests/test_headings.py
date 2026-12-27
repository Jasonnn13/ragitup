import io
from pathlib import Path

import docx
import pytest
from docx.enum.style import WD_STYLE_TYPE

from ragitup.knowledge import parsing
from ragitup.knowledge.chunking import Rules
from ragitup.knowledge.headings import split_by_heading
from ragitup.knowledge.parsing import Block, UnreadableFile, read_blocks

ENDS = ["\n", ".", "?", "!", ";"]


def split(
    blocks: list[Block], kind: str, deepest: int = 0, combine: bool = False, size: int = 512
) -> list[str] | None:
    return split_by_heading(blocks, kind, deepest, combine, Rules(size, 0, ENDS))


def lines(text: str) -> list[Block]:
    """Plain text, in which nothing says what a heading is."""
    return [Block(line) for line in text.splitlines(keepends=True)]


def looks(text: str) -> list[Block]:
    """A PDF from the thorough reader. * marks what it recognized as a heading."""
    return [Block(line.lstrip("*"), 1, line.startswith("*")) for line in text.splitlines(True)]


def test_markdown_headings_are_named_in_each_passage(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(
        b"Welcome.\n# Leave\n## Vacation\n25 days.\n## Sick days\nCall us.\n"
        b"# Code\n```\n# not a heading\n```\n"
    )
    assert split(read_blocks(path, "txt"), "manual") == [
        "Welcome.",
        "Leave > Vacation\n25 days.",
        "Leave > Sick days\nCall us.",
        "Code\n```\n# not a heading\n```",
    ]


def test_word_headings_and_styles_based_on_them(tmp_path: Path) -> None:
    document = docx.Document()
    own = document.styles.add_style("Company title", WD_STYLE_TYPE.PARAGRAPH)
    own.base_style = document.styles["Heading 1"]
    document.add_paragraph("Leave", "Company title")
    document.add_heading("Vacation", 2)
    document.add_paragraph("25 days.")
    # Only the style counts, not the look of the text.
    document.add_paragraph("1.1 Not a heading")
    buffer = io.BytesIO()
    document.save(buffer)
    path = tmp_path / "file"
    path.write_bytes(buffer.getvalue())
    found = split(read_blocks(path, "docx"), "manual")
    assert found == ["Leave > Vacation\n25 days.\n1.1 Not a heading"]


@pytest.mark.parametrize(
    ("kind", "text", "passages"),
    [
        (
            "manual",
            "*Chapter 3 Staff\n*Leave\n25 days.\n*Pay\nMonthly.\n*Chapter 4 Rooms\n*Keys\nAsk.\n",
            [
                "Chapter 3 Staff > Leave\n25 days.",
                "Chapter 3 Staff > Pay\nMonthly.",
                "Chapter 4 Rooms > Keys\nAsk.",
            ],
        ),
        (
            "manual",
            "*2 Setup\n*2.1 Power\nPlug it in.\n*SAFETY\nKeep dry.\n*3 Use\nPress start.\n",
            [
                "2 Setup > 2.1 Power\nPlug it in.",
                "2 Setup > 2.1 Power > SAFETY\nKeep dry.",
                "3 Use\nPress start.",
            ],
        ),
        (
            "paper",
            "*Abstract\nShort.\n*Our Method\nNew.\n*References\nMany.\n",
            ["Abstract\nShort.", "Our Method\nNew.", "References\nMany."],
        ),
        (
            "book",
            "*Part One\n*Chapter 1\n*The Storm\nRain.\n*Chapter 2\nSun.\n*Epilogue\nEnd.\n",
            [
                "Part One > Chapter 1 > The Storm\nRain.",
                "Part One > Chapter 2\nSun.",
                "Part One > Epilogue\nEnd.",
            ],
        ),
    ],
)
def test_levels_are_guessed_from_words_and_numbers(
    kind: str, text: str, passages: list[str]
) -> None:
    assert split(looks(text), kind) == passages


def test_laws_and_contracts_in_plain_text() -> None:
    text = (
        "CHAPTER II Duties\nArticle 5\nNotice\nTell the buyer.\n"
        "Article 6. The seller pays within 14 days, as Article 5 says.\n"
        "Section 7 of this law does not apply.\n§ 8 Costs\nNone.\n"
    )
    assert split(lines(text), "laws") == [
        "CHAPTER II Duties > Article 5\nNotice\nTell the buyer.",
        "CHAPTER II Duties > Article 6\n"
        "Article 6. The seller pays within 14 days, as Article 5 says.\n"
        "Section 7 of this law does not apply.",
        "CHAPTER II Duties > § 8 Costs\nNone.",
    ]


def test_article_joined_with_its_text() -> None:
    # Docling returns whole paragraphs, sometimes with the heading in the same one.
    text = (
        "The seller sends the goods within ten days after the order, " + "or later. " * 6 + "End."
    )
    blocks = looks(f"*CHAPTER I\nArticle 1 {text}\nArticle 2 {text}\n")
    assert split(blocks, "laws") == [
        f"CHAPTER I > Article 1\nArticle 1 {text}",
        f"CHAPTER I > Article 2\nArticle 2 {text}",
    ]
    # A short line can be the middle of a sentence.
    assert split(lines("As the rules in\nArticle 6 GDPR say, wait.\n"), "laws") is None


def test_headings_cannot_multiply_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parsing, "MAX_CHARACTERS", 5_000)
    blocks = looks(f"*1 {'A' * 100}\n" + "*1.1 B\nx\n" * 100)
    with pytest.raises(UnreadableFile, match="too long"):
        split(blocks, "manual")


def test_contents_and_steps_are_not_headings() -> None:
    text = "Chapter 1 Start ........ 3\nChapter 1 Start\n1. Press the button\n2. Wait\n"
    assert split(lines(text), "manual") == [
        "Chapter 1 Start ........ 3",
        "Chapter 1 Start\n1. Press the button\n2. Wait",
    ]


def test_numbers_are_headings_if_there_is_a_second_level() -> None:
    text = "1 Start\n1.1 Power\nPlug it in.\n1.2 Screen\n24 Inches wide, or more.\n3.5 10.2\n"
    assert split(lines(text), "manual") == [
        "1 Start > 1.1 Power\nPlug it in.",
        "1 Start > 1.2 Screen\n24 Inches wide, or more.\n3.5 10.2",
    ]


def test_headings_below_the_deepest_level_start_no_passage() -> None:
    blocks = looks("*1 A\nOne.\n*1.1 B\nTwo.\n*1.1.1 C\nThree.\n*2 D\nFour.\n")
    assert split(blocks, "manual", deepest=1) == [
        "1 A\nOne.\n1.1 B\nTwo.\n1.1.1 C\nThree.",
        "2 D\nFour.",
    ]
    assert split(blocks, "manual", deepest=2) == [
        "1 A\nOne.",
        "1 A > 1.1 B\nTwo.\n1.1.1 C\nThree.",
        "2 D\nFour.",
    ]


def test_short_neighbors_are_joined_until_a_passage_is_full() -> None:
    blocks = looks("*1 A\n*1.1 B\nTwo.\n*1.2 C\nThree.\n*2 D\nFour.\n")
    assert split(blocks, "manual", combine=True) == [
        "1 A\n1.1 B\nTwo.\n\n1.2 C\nThree.",
        "2 D\nFour.",
    ]
    long = "Long text. " * 20
    blocks = looks(f"*1 A\n*1.1 B\n{long}\n*1.2 C\n{long}\n")
    found = split(blocks, "manual", combine=True, size=100)
    assert found == [f"1 A > 1.1 B\n{long}".strip(), f"1 A > 1.2 C\n{long}".strip()]


def test_each_part_of_a_long_section_keeps_its_heading() -> None:
    text = " ".join(f"Sentence number {n} ends here." for n in range(60))
    found = split(looks(f"*Leave\n{text}\n"), "manual", size=100)
    assert found is not None
    assert len(found) > 3
    assert all(passage.startswith("Leave\nSentence") for passage in found)
    assert all(len(passage) <= 400 for passage in found)
    assert " ".join(passage.removeprefix("Leave\n") for passage in found) == text


def test_table_in_a_long_section_keeps_the_heading() -> None:
    rows = [Block(f"Bonn {n}\t120\n", 1, table=1) for n in range(60)]
    blocks = [*looks("*Limits\nPer night.\n"), Block("City\tEuros\n", 1, table=1), *rows]
    rules = Rules(100, 0, ENDS, tables_apart=True, table_context=20)
    found = split_by_heading(blocks, "manual", 0, True, rules)
    assert found is not None
    assert found[0] == "Limits\nPer night."
    assert len(found) > 2
    assert all(text.startswith("Limits\nPer night.\nCity\tEuros\nBonn") for text in found[1:])


def test_no_headings() -> None:
    assert split(lines("Just some text.\nAnd more.\n"), "manual") is None
