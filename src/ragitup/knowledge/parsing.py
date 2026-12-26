"""Reads the text out of uploaded files.

A small file can unpack into far more than fits in memory, so everything here has a limit.
"""

import csv
import io
import re
import shutil
import tempfile
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import IO

import docx
from docx.table import Table, _Cell
from pypdf import PdfReader

KINDS = {".pdf": "pdf", ".docx": "docx", ".txt": "txt", ".md": "txt", ".csv": "csv"}
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_PAGES = 10_000
MAX_CHARACTERS = 50_000_000
TOO_LONG = "This file is too long. Split it into smaller files."


class UnreadableFile(Exception):
    """The file cannot be used. The message is shown to the person who uploaded it."""


def read_text(path: Path, kind: str) -> str:
    if path.stat().st_size == 0:
        raise UnreadableFile("This file is empty.")
    pieces = []
    length = 0
    readers = {"pdf": _read_pdf, "docx": _read_docx, "txt": _read_txt, "csv": _read_csv}
    for piece in readers[kind](path):
        length += len(piece)
        if length > MAX_CHARACTERS:
            raise UnreadableFile(TOO_LONG)
        pieces.append(piece)
    text = "".join(pieces).rstrip("\n")
    if not text.strip():
        raise UnreadableFile(
            "No text was found. If this is a scan or a photo, convert it to a file with"
            " selectable text first."
        )
    return text


def _read_pdf(path: Path) -> Iterator[str]:
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise UnreadableFile("This PDF is protected with a password. Remove it and try again.")
        if len(reader.pages) > MAX_PAGES:
            raise UnreadableFile(TOO_LONG)
        for page in reader.pages:
            yield page.extract_text() + "\n"
    except UnreadableFile:
        raise
    except Exception as error:  # pypdf raises many different types for damaged files
        raise UnreadableFile("This PDF is damaged and cannot be read.") from error


def _read_docx(path: Path) -> Iterator[str]:
    try:
        with tempfile.TemporaryFile() as copy:
            _copy_archive(path, copy)
            document = docx.Document(copy)
        for block in document.iter_inner_content():
            if isinstance(block, Table):
                yield from _read_table(block)
            else:
                yield block.text + "\n"
    except UnreadableFile:
        raise
    except Exception as error:  # python-docx raises many different types for damaged files
        raise UnreadableFile("This Word file is damaged and cannot be read.") from error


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


def _read_table(table: Table) -> Iterator[str]:
    """Return a cell merged over columns once, and a cell merged over rows on each row.

    python-docx repeats a cell for every column it covers, and a file can claim billions.
    """
    above: dict[int, str] = {}
    for row in table.rows:
        column = 0
        for cell in row._tr.tc_lst:
            continues = cell.vMerge == "continue"
            text = above.get(column, "") if continues else _Cell(cell, table).text
            above[column] = text
            yield "\t" + text if column else text
            column += cell.grid_span
        yield "\n"


def _read_txt(path: Path) -> Iterator[str]:
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif b"\0" in data:
        raise UnreadableFile("This is not a plain text file.")
    else:
        encoding = "utf-8-sig"
    try:
        yield data.decode(encoding)
    except UnicodeDecodeError:
        yield data.decode("cp1252", errors="replace")


def _read_csv(path: Path) -> Iterator[str]:
    """Return one line per row, with tabs between the cells, like a table in a Word file."""
    text = "".join(_read_txt(path))
    # Excel separates cells with semicolons in many countries.
    header = re.sub(r'"[^"]*"', "", text.split("\n", 1)[0])
    delimiter = max(",;\t", key=header.count)
    try:
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            if any(cell.strip() for cell in row):
                yield "\t".join(" ".join(cell.split()) for cell in row) + "\n"
    except csv.Error as error:
        raise UnreadableFile("This CSV file is damaged. Save it as CSV again.") from error
