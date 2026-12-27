"""Reads the text out of uploaded files.

A small file can unpack into far more than fits in memory, so everything here has a limit.
"""

import csv
import io
import re
import shutil
import tempfile
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import docx
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

from ragitup.knowledge.layout import LayoutError, read_layout

KINDS = {".pdf": "pdf", ".docx": "docx", ".txt": "txt", ".md": "txt", ".csv": "csv"}
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_PAGES = 10_000
MAX_CHARACTERS = 50_000_000
# Lines, paragraphs and table rows. Each needs about 100 bytes of memory besides its text.
MAX_BLOCKS = 2_000_000
# As many as Excel allows.
MAX_COLUMNS = 16_384
TOO_LONG = "This file is too long. Split it into smaller files."


class UnreadableFile(Exception):
    """The file cannot be used. The message is shown to the person who uploaded it."""


@dataclass(frozen=True, slots=True)
class Block:
    """A paragraph, line, heading or table row. All texts together are the text of the file."""

    text: str
    # Pages count from 1. Only PDFs have them.
    page: int = 0
    heading: bool = False
    # 1 is the highest. 0 means that the file does not say it.
    level: int = 0
    # Which table of the file this is a row of.
    table: int = 0
    # The column and text of each cell, unless they are the parts of the text between tabs.
    row: tuple[tuple[int, str], ...] = ()

    @property
    def cells(self) -> tuple[tuple[int, str], ...]:
        if self.row or not self.table:
            return self.row
        return tuple(enumerate(self.text.rstrip("\n").split("\t")))


def read_text(blocks: list[Block]) -> str:
    return "".join(block.text for block in blocks).rstrip("\n")


def within_limit(texts: Iterable[str]) -> list[str]:
    """Return the texts, but stop early if names repeated in each of them add up to too much."""
    kept = []
    length = 0
    for text in texts:
        length += len(text)
        if length > MAX_CHARACTERS:
            raise UnreadableFile(TOO_LONG)
        kept.append(text)
    return kept


def read_blocks(path: Path, kind: str, thorough: bool = False) -> list[Block]:
    """Read a file. Thorough finds headings, columns and tables in a PDF, but takes longer."""
    if path.stat().st_size == 0:
        raise UnreadableFile("This file is empty.")
    readers = {"pdf": _read_pdf, "docx": _read_docx, "txt": _read_txt, "csv": _read_csv}
    if thorough:
        readers["pdf"] = _read_pdf_thoroughly
    blocks = list(_limited(readers[kind](path)))
    if not any(block.text.strip() for block in blocks):
        raise UnreadableFile(
            "No text was found. If this is a scan or a photo, convert it to a file with"
            " selectable text first."
        )
    return blocks


def _limited(blocks: Iterable[Block]) -> Iterator[Block]:
    length = 0
    for count, block in enumerate(blocks, 1):
        length += len(block.text)
        if length > MAX_CHARACTERS or count > MAX_BLOCKS:
            raise UnreadableFile(TOO_LONG)
        yield block


def _read_pdf_thoroughly(path: Path) -> Iterator[Block]:
    # The fast reader refuses unusable files with a clear reason, and knows how long to wait.
    pages = max((block.page for block in _limited(_read_pdf(path))), default=0)
    try:
        found = read_layout(path, pages)
    except LayoutError as error:
        raise UnreadableFile(str(error)) from error
    for item in found:
        if "cells" in item:
            cells = [(column, text) for column, text in item["cells"]]
            yield _row(cells, item["table"], item["page"])
        else:
            yield Block(item["text"] + "\n", item["page"], item["heading"])


def _row(cells: list[tuple[int, str]], table: int, page: int = 0) -> Block:
    text = "\t".join(text for _, text in cells) + "\n"
    return Block(text, page, table=table, row=tuple(cells))


def _read_pdf(path: Path) -> Iterator[Block]:
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise UnreadableFile("This PDF is protected with a password. Remove it and try again.")
        if len(reader.pages) > MAX_PAGES:
            raise UnreadableFile(TOO_LONG)
        for number, page in enumerate(reader.pages, 1):
            for line in (page.extract_text() + "\n").splitlines(keepends=True):
                yield Block(line, number)
    except UnreadableFile:
        raise
    except Exception as error:  # pypdf raises many different types for damaged files
        raise UnreadableFile("This PDF is damaged and cannot be read.") from error


def _read_docx(path: Path) -> Iterator[Block]:
    try:
        with tempfile.TemporaryFile() as copy:
            _copy_archive(path, copy)
            document = docx.Document(copy)
        tables = 0
        for block in document.iter_inner_content():
            if isinstance(block, Table):
                tables += 1
                yield from _read_table(block, tables)
            else:
                level = _heading_level(block)
                yield Block(block.text + "\n", heading=level > 0, level=level)
    except UnreadableFile:
        raise
    except Exception as error:  # python-docx raises many different types for damaged files
        raise UnreadableFile("This Word file is damaged and cannot be read.") from error


def _heading_level(paragraph: Paragraph) -> int:
    """Return the level of Word's own heading styles and of styles based on them, or 0."""
    style = paragraph.style
    for _ in range(10):  # A damaged file could name two styles as each other's base.
        if style is None:
            break
        if found := re.fullmatch(r"heading ([1-9])", style.name or "", re.IGNORECASE):
            return int(found[1])
        style = style.base_style
    return 0


def _copy_archive(path: Path, target: IO[bytes]) -> None:
    """Copy an archive, unpacking no more of each entry than the size it states.

    python-docx unpacks an entry completely, even if it is much larger than it claims to be.
    """
    with zipfile.ZipFile(path) as archive, zipfile.ZipFile(target, "w") as copy:
        entries = archive.infolist()
        if sum(entry.file_size for entry in entries) > MAX_UNPACKED_BYTES:
            raise UnreadableFile("This Word file is too large once unpacked.")
        for entry in entries:
            # Python cannot limit how much it unpacks at once for the other methods.
            if entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                raise UnreadableFile("This Word file is packed in an unusual way.")
            with archive.open(entry) as source, copy.open(entry.filename, "w") as part:
                shutil.copyfileobj(source, part)


def _read_table(table: Table, number: int) -> Iterator[Block]:
    """Return a cell merged over columns once, and a cell merged over rows on each row.

    python-docx repeats a cell for every column it covers, and a file can claim billions.
    """
    above: dict[int, str] = {}
    for row in table.rows:
        column = 0
        cells = []
        for cell in row._tr.tc_lst:
            continues = cell.vMerge == "continue"
            text = above.get(column, "") if continues else _Cell(cell, table).text
            above[column] = text
            cells.append((column, text))
            column += cell.grid_span
        yield _row(cells, number)


def _read_txt(path: Path) -> Iterator[Block]:
    """Return each line, with the level of headings in Markdown."""
    in_code = False
    for line in io.StringIO(_decoded(path), newline=""):
        if line.lstrip().startswith("```"):
            in_code = not in_code
        found = None if in_code else re.match(r"(#{1,6})\s+\S", line)
        yield Block(line, heading=found is not None, level=len(found[1]) if found else 0)


def _decoded(path: Path) -> str:
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif b"\0" in data:
        raise UnreadableFile("This is not a plain text file.")
    else:
        encoding = "utf-8-sig"
    try:
        return data.decode(encoding)
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _read_csv(path: Path) -> Iterator[Block]:
    """Return one line per row, with tabs between the cells, like a table in a Word file."""
    text = _decoded(path)
    # Excel separates cells with semicolons in many countries.
    header = re.sub(r'"[^"]*"', "", text.split("\n", 1)[0])
    delimiter = max(",;\t", key=header.count)
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            if len(row) > MAX_COLUMNS:
                raise UnreadableFile(f"This table has more than {MAX_COLUMNS:,} columns.")
            if any(cell.strip() for cell in row):
                yield Block("\t".join(" ".join(cell.split()) for cell in row) + "\n", table=1)
    except csv.Error as error:
        raise UnreadableFile("This CSV file is damaged. Save it as CSV again.") from error
