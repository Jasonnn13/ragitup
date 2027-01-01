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
from dataclasses import dataclass, replace
from datetime import datetime
from email import message_from_bytes
from email.header import decode_header
from email.message import EmailMessage
from email.policy import default as email_policy
from pathlib import Path, PurePosixPath
from typing import IO, Any

import docx
from docx.document import Document
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from openpyxl.xml.functions import iterparse
from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.shapes.autoshape import Shape
from pptx.shapes.base import BaseShape
from pptx.shapes.graphfrm import GraphicFrame
from pptx.shapes.group import GroupShape
from pptx.slide import Slide
from pptx.table import Table as SlideTable
from pptx.table import _Cell as SlideCell
from pypdf import PageObject, PdfReader

from ragitup.characters import without_halves
from ragitup.knowledge.layout import Box, LayoutError, read_layout, read_scans
from ragitup.knowledge.webpage import (
    BrokenWebPage,
    WebPage,
    decode_html,
    decode_text,
    read_html,
)

KINDS = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".xlsx": "xlsx",
    ".pptx": "pptx",
    ".txt": "txt",
    ".md": "txt",
    ".csv": "csv",
    ".html": "html",
    ".htm": "html",
    ".eml": "eml",
    ".png": "picture",
    ".jpg": "picture",
    ".jpeg": "picture",
    ".webp": "picture",
    ".tif": "picture",
    ".tiff": "picture",
    ".bmp": "picture",
}
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_PAGES = 10_000
MAX_CHARACTERS = 50_000_000
# Lines, paragraphs and table rows. Each needs about 100 bytes of memory besides its text.
MAX_BLOCKS = 2_000_000
# As many as Excel allows.
MAX_COLUMNS = 16_384
MAX_ROWS = 1_048_576
# Empty ones count too, because each one takes time.
MAX_CELLS = 50_000_000
# An email to thousands of people has a very long header.
MAX_HEADER = 10_000
MAX_ATTACHMENTS = 50
TOO_LONG = "This file is too long. Split it into smaller files."


class UnreadableFile(Exception):
    """The file cannot be used. The message is shown to the person who uploaded it."""


class NoText(UnreadableFile):
    """The file is fine, but there is no text in it."""


@dataclass(frozen=True, slots=True)
class Block:
    """A paragraph, line, heading or table row. All texts together are the text of the file."""

    text: str
    # Pages count from 1. Only PDFs, slides and pictures have them.
    page: int = 0
    heading: bool = False
    # 1 is the highest. 0 means that the file does not say it.
    level: int = 0
    # Which table of the file this is a row of.
    table: int = 0
    # The column and text of each cell, unless they are the parts of the text between tabs.
    row: tuple[tuple[int, str], ...] = ()
    # Part of a table of contents, according to the file or the layout.
    contents: bool = False
    # The name of the sheet, if the file has several.
    sheet: str = ""

    @property
    def cells(self) -> tuple[tuple[int, str], ...]:
        if self.row or not self.table:
            return self.row
        return tuple(enumerate(self.text.rstrip("\n").split("\t")))


@dataclass(frozen=True)
class Place:
    """Where a picture is in a PDF."""

    page: int
    # Left, top, right and bottom as parts of the page.
    box: Box = (0, 0, 1, 1)
    # Its caption.
    about: str = ""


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


def page_ranges(text: str) -> list[range]:
    """Understand pages like "1-10, 15". Raise ValueError if that is not possible."""
    ranges = []
    for part in text.replace("–", "-").split(","):
        first, dash, last = part.partition("-")
        pages = range(int(first), int(last if dash else first) + 1)
        if not pages or pages[0] < 1 or pages[-1] > MAX_PAGES:
            raise ValueError
        ranges.append(pages)
    return ranges


def read_blocks(
    path: Path,
    kind: str,
    thorough: bool = False,
    pages: str = "",
    scans: bool = False,
    places: list[Place] | None = None,
) -> list[Block]:
    """Read a file. Thorough finds headings, columns and tables in a PDF, but takes longer.

    pages chooses pages of a PDF. Empty means all of them. With scans, the text in the pictures of
    pages without any other text is read too. Adds the pictures of a PDF to places.
    """
    if kind == "pdf":
        _refuse_empty(path)
        chosen = page_ranges(pages) if pages else []
        found = _read_pdf(path, chosen, thorough, scans, [] if places is None else places)
        blocks = list(_limited(found))
    else:
        blocks = list(each_block(path, kind))
    if not any(block.text.strip() for block in blocks):
        hint = " If this is a scan, turn on “Read scanned pages” in the settings."
        raise NoText("No text was found." + (hint if kind == "pdf" and not scans else ""))
    return blocks


def each_block(path: Path, kind: str) -> Iterator[Block]:
    """Read any file but a PDF, only as far as it is needed."""
    _refuse_empty(path)
    readers = {
        "docx": _read_docx,
        "xlsx": _read_xlsx,
        "pptx": _read_pptx,
        "txt": _read_txt,
        "csv": _read_csv,
        "html": _read_html,
        "eml": _read_email,
        "picture": _read_picture,
    }
    return _limited(readers[kind](path))


def _refuse_empty(path: Path) -> None:
    if path.stat().st_size == 0:
        raise UnreadableFile("This file is empty.")


def _limited(blocks: Iterable[Block]) -> Iterator[Block]:
    length = 0
    for count, block in enumerate(blocks, 1):
        length += len(block.text)
        if length > MAX_CHARACTERS or count > MAX_BLOCKS:
            raise UnreadableFile(TOO_LONG)
        yield replace(block, text=without_halves(block.text))


def _read_pdf(
    path: Path, chosen: list[range], thorough: bool, scans: bool, places: list[Place]
) -> Iterator[Block]:
    # The fast reader refuses unusable files with a clear reason, and knows which pages exist.
    scanned: list[int] = []
    blocks = list(_limited(_read_pdf_text(path, chosen, scanned)))
    only_pictures = set(scanned)
    if not scans:
        scanned = []
    pages = {block.page for block in blocks}.difference(scanned)
    items: list[dict[str, Any]] = []
    try:
        if thorough and pages:
            items = [
                item for item in read_layout(path, min(pages), max(pages)) if item["page"] in pages
            ]
            blocks = _found(items)
        blocks = [block for block in blocks if block.page in pages]
        if scanned:
            tables = max((block.table for block in blocks), default=0)
            found = read_scans(path, scanned)
            blocks += _found(found, tables)
            items += found
    except LayoutError as error:
        raise UnreadableFile(str(error)) from error
    # A page on which nothing could be read is a picture as a whole.
    only_pictures.difference_update(block.page for block in blocks if block.text.strip())
    places += [Place(page) for page in only_pictures]
    places += [
        Place(item["page"], tuple(item["picture"]), item["about"])
        for item in items
        if "picture" in item and item["page"] not in only_pictures
    ]
    places.sort(key=lambda place: place.page)
    yield from sorted(blocks, key=lambda block: block.page)


def _read_picture(path: Path) -> Iterator[Block]:
    try:
        yield from _found(read_scans(path, []))
    except LayoutError as error:
        raise UnreadableFile(str(error)) from error


def _found(items: list[dict[str, Any]], tables: int = 0) -> list[Block]:
    """Return what Docling found as blocks. Tables are counted on from the given number."""
    blocks = []
    for item in items:
        if "cells" in item:
            cells = [(column, text) for column, text in item["cells"]]
            blocks.append(_row(cells, tables + item["table"], item["page"], item["contents"]))
        elif "text" in item:
            blocks.append(Block(item["text"] + "\n", item["page"], item["heading"]))
    return blocks


def _row(cells: list[tuple[int, str]], table: int, page: int = 0, contents: bool = False) -> Block:
    text = "\t".join(text for _, text in cells) + "\n"
    return Block(text, page, table=table, row=tuple(cells), contents=contents)


def _read_pdf_text(path: Path, chosen: list[range], scanned: list[int]) -> Iterator[Block]:
    """Return the lines of each page. Adds the pages to scanned that only have pictures."""
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise UnreadableFile("This PDF is protected with a password. Remove it and try again.")
        if len(reader.pages) > MAX_PAGES:
            raise UnreadableFile(TOO_LONG)
        numbers = list(range(1, len(reader.pages) + 1))
        if chosen:
            wanted = {number for pages in chosen for number in pages}
            numbers = [number for number in numbers if number in wanted]
        if chosen and not numbers:
            raise UnreadableFile(
                f"This PDF has only {len(reader.pages)} pages. Change the pages to read."
            )
        for number in numbers:
            page = reader.pages[number - 1]
            text = page.extract_text()
            if not text.strip() and _has_picture(page):
                scanned.append(number)
            for line in (text + "\n").splitlines(keepends=True):
                yield Block(line, number)
    except UnreadableFile:
        raise
    except Exception as error:  # pypdf raises many different types for damaged files
        raise UnreadableFile("This PDF is damaged and cannot be read.") from error


def _has_picture(page: PageObject) -> bool:
    resources = page.get("/Resources")
    return bool(resources is not None and resources.get_object().get("/XObject"))


def open_word(path: Path) -> Document:
    with tempfile.TemporaryFile() as copy:
        _copy_archive(path, copy, "Word")
        return docx.Document(copy)


def _read_docx(path: Path) -> Iterator[Block]:
    try:
        document = open_word(path)
        tables = 0
        for block in document.iter_inner_content():
            if isinstance(block, Table):
                tables += 1
                yield from _read_table(block, tables)
            else:
                level = heading_level(block)
                contents = (
                    block.style is not None and "toc" in (block.style.name or "").lower().split()
                )
                yield Block(block.text + "\n", heading=level > 0, level=level, contents=contents)
    except UnreadableFile:
        raise
    except Exception as error:  # python-docx raises many different types for damaged files
        raise UnreadableFile("This Word file is damaged and cannot be read.") from error


def heading_level(paragraph: Paragraph) -> int:
    """Return the level of Word's own heading styles and of styles based on them, or 0."""
    style = paragraph.style
    for _ in range(10):  # A damaged file could name two styles as each other's base.
        if style is None:
            break
        if found := re.fullmatch(r"heading ([1-9])", style.name or "", re.IGNORECASE):
            return int(found[1])
        style = style.base_style
    return 0


def _copy_archive(path: Path, target: IO[bytes], program: str) -> None:
    """Copy an archive, unpacking no more of each entry than the size it states.

    The libraries unpack an entry completely, even if it is much larger than it claims to be.
    """
    with path.open("rb") as file:
        if file.read(8) == bytes.fromhex("d0cf11e0a1b11ae1"):
            raise UnreadableFile(
                f"This {program} file is protected with a password or has an old format. Save it"
                " again without a password."
            )
    with zipfile.ZipFile(path) as archive, zipfile.ZipFile(target, "w") as copy:
        entries = archive.infolist()
        if sum(entry.file_size for entry in entries) > MAX_UNPACKED_BYTES:
            raise UnreadableFile(f"This {program} file is too large once unpacked.")
        for entry in entries:
            # Python cannot limit how much it unpacks at once for the other methods.
            if entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                raise UnreadableFile(f"This {program} file is packed in an unusual way.")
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


def _read_xlsx(path: Path) -> Iterator[Block]:
    """Return the rows of each visible sheet, under the name of the sheet if there are several."""
    try:
        with tempfile.TemporaryFile() as copy:
            _copy_archive(path, copy, "Excel")
            # shortcut: without its limits, a merged cell counts only for its first column; read
            # the whole sheet into memory if the names of merged columns are needed
            book = load_workbook(copy, read_only=True, data_only=True)
            visited = 0

            def rows_of(sheet: Any) -> Iterator[Any]:
                nonlocal visited
                sheet.reset_dimensions()  # Some programs write a wrong size, which hides rows.
                for row in sheet.iter_rows(max_row=MAX_ROWS):
                    visited += len(row) + 1
                    if visited > MAX_CELLS:
                        raise UnreadableFile(TOO_LONG)
                    yield row

            # The builder may not know of a hidden sheet, so its text must not get into answers.
            # A damaged file can list one large sheet thousands of times, so each counts once.
            visible = {
                sheet._worksheet_path: sheet
                for sheet in book.worksheets
                if sheet.sheet_state == "visible"
            }
            sheets = list(visible.values())
            for number, sheet in enumerate(sheets, 1):
                name = " ".join(sheet.title.split()) if len(sheets) > 1 else ""
                rows = _sheet_rows(rows_of(sheet), _hidden_columns(sheet), number, name)
                first = next(rows, None)
                if first and name:
                    yield Block(name + "\n", heading=True, level=1, sheet=name)
                if first:
                    yield first
                yield from rows
            book.close()
    except UnreadableFile:
        raise
    except Exception as error:  # openpyxl raises many different types for damaged files
        raise UnreadableFile("This Excel file is damaged and cannot be read.") from error


def _hidden_columns(sheet: Any) -> set[int]:
    """Return the hidden columns, counted from 0. Hidden rows stay: a filter hides them too."""
    hidden: set[int] = set()
    listed = 0
    # openpyxl does not tell this about a sheet that it reads row by row.
    with sheet._get_source() as source:
        for _, element in iterparse(source, events=("start",)):
            name = element.tag.rpartition("}")[2]
            if name == "sheetData":
                break
            if name == "col" and element.get("hidden") in {"1", "true"}:
                first = max(int(element.get("min")), 1)
                columns = range(first - 1, min(int(element.get("max")), MAX_COLUMNS))
                listed += len(columns)
                if listed > MAX_COLUMNS:  # Only a damaged file lists a column twice.
                    raise UnreadableFile("This Excel file is damaged and cannot be read.")
                hidden.update(columns)
    return hidden


def _sheet_rows(rows: Iterable[Any], hidden: set[int], table: int, name: str) -> Iterator[Block]:
    """Return the rows with text. Single cells above the column names are a title, not a row."""
    above: list[str] = []
    length = 0  # Many cells can share one long text, so what is kept needs a limit too.
    start = -1  # Where the table begins. Many people leave the first column empty.
    for row in rows:
        if len(row) > MAX_COLUMNS:
            raise UnreadableFile(f"This table has more than {MAX_COLUMNS:,} columns.")
        if hidden:
            row = [cell for column, cell in enumerate(row) if column not in hidden]
        cells = within_limit(map(_cell_text, row))
        while cells and not cells[-1]:
            cells.pop()
        if not cells:
            continue
        if start < 0 and sum(map(bool, cells)) == 1:
            length += len(cells[-1])
            if length > MAX_CHARACTERS:
                raise UnreadableFile(TOO_LONG)
            above.append(cells[-1] + "\n")
            continue
        if start < 0:
            start = next(column for column, text in enumerate(cells) if text)
            yield from (Block(title, sheet=name) for title in above)
        # Text to the left of the table joins the first column, so the others keep their names.
        first = " ".join(filter(None, cells[: start + 1]))
        yield Block("\t".join([first, *cells[start + 1 :]]) + "\n", table=table, sheet=name)
    if start < 0:  # A list with a single column.
        yield from (Block(text, table=table, sheet=name) for text in above)


def _cell_text(cell: Any) -> str:
    """Return the value of a cell much like Excel shows it."""
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(" ").removesuffix(" 00:00:00")
    if isinstance(value, int | float) and not isinstance(value, bool):
        # Quoted text in a number format is only written behind the number.
        if "%" in re.sub(r'"[^"]*"', "", (cell.number_format or "")[:255]):
            return f"{value * 100:.15g}%"
        return str(value) if isinstance(value, int) else f"{value:.15g}"
    return " ".join(str(value).split())


def shown_slides(path: Path) -> Iterator[tuple[int, Slide]]:
    """Return each slide that is shown, with its number."""
    with tempfile.TemporaryFile() as copy:
        _copy_archive(path, copy, "PowerPoint")
        slides = Presentation(copy).slides
    if len(slides) > MAX_PAGES:
        raise UnreadableFile(TOO_LONG)
    seen = set()
    for page, slide in enumerate(slides, 1):
        # A damaged file can list one large slide thousands of times.
        if slide.part.partname in seen:
            continue
        seen.add(slide.part.partname)
        # Like a hidden sheet, a hidden slide must not get into answers unnoticed.
        if slide._element.get("show") not in {"0", "false"}:
            yield page, slide


def title_of(slide: Slide) -> str:
    title = slide.shapes.title
    return "" if title is None else " ".join(title.text_frame.text.split())


def _read_pptx(path: Path) -> Iterator[Block]:
    """Return the title, text, tables and notes of each slide that is shown."""
    try:
        tables = 0
        seen = set()
        for page, slide in shown_slides(path):
            title = slide.shapes.title
            if text := title_of(slide):
                yield Block(text + "\n", page, heading=True, level=1)
            for shape in shapes_of(slide.shapes):
                if isinstance(shape, GraphicFrame) and shape.has_table:
                    tables += 1
                    yield from _slide_table(shape.table, tables, page)
                elif isinstance(shape, Shape) and (title is None or shape != title):
                    yield from _lines(shape.text_frame.text, page)
            if not slide.has_notes_slide or slide.notes_slide.part.partname in seen:
                continue
            seen.add(slide.notes_slide.part.partname)
            if notes := slide.notes_slide.notes_text_frame:
                yield from _lines(notes.text, page)
    except UnreadableFile:
        raise
    except Exception as error:  # python-pptx raises many different types for damaged files
        raise UnreadableFile("This PowerPoint file is damaged and cannot be read.") from error


def shapes_of(shapes: Iterable[BaseShape]) -> Iterator[BaseShape]:
    """Return the shapes, also those in groups, without dates, footers and slide numbers."""
    repeated = {PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.FOOTER, PP_PLACEHOLDER.SLIDE_NUMBER}
    for shape in shapes:
        if isinstance(shape, GroupShape):
            yield from shapes_of(shape.shapes)
        elif not shape.is_placeholder or shape.placeholder_format.type not in repeated:
            yield shape


def _lines(text: str, page: int) -> Iterator[Block]:
    for line in text.splitlines():
        if line.strip():
            yield Block(line.strip() + "\n", page)


def _slide_table(table: SlideTable, number: int, page: int) -> Iterator[Block]:
    """Return a cell merged over columns once, and a cell merged over rows on each row."""
    above: dict[int, str] = {}
    # python-pptx searches all rows again for each row, and all cells for each cell.
    for row in table._tbl.tr_lst:
        cells = []
        for column, cell in enumerate(row.tc_lst):
            if cell.hMerge:
                continue
            if not cell.vMerge:
                above[column] = " ".join(SlideCell(cell, table).text.split())
            cells.append((column, above.get(column, "")))
        yield _row(cells, number, page)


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


def _read_html(path: Path) -> Iterator[Block]:
    data = path.read_bytes()
    is_utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    page = _web_page(_decoded(path) if is_utf16 else decode_html(data))
    if page.title and page.title not in page.text:
        yield Block(page.title + "\n")
    yield from _page_blocks(page)


def _web_page(html: str) -> WebPage:
    try:
        return read_html(html.removeprefix("\ufeff"))
    except BrokenWebPage as error:
        raise UnreadableFile(str(error)) from error


def _page_blocks(page: WebPage) -> Iterator[Block]:
    try:
        for line in page.lines():
            heading, text = line.level > 0, line.text + "\n"
            yield Block(text, heading=heading, level=line.level, table=line.table, row=line.cells)
    except BrokenWebPage as error:
        raise UnreadableFile(str(error)) from error


class _Header(str):
    """A header of an email as plain text.

    The headers of the standard library need minutes to understand some very long values.
    """

    def __new__(cls, name: str, value: str) -> "_Header":
        return super().__new__(cls, value[:MAX_HEADER])

    @property
    def content_disposition(self) -> str:
        return self.partition(";")[0].strip().lower()


_EMAIL_POLICY = email_policy.clone(header_factory=_Header)


def _header_text(value: str) -> str:
    """Decode the letters that a header cannot have directly, such as "=?utf-8?q?K=C3=B6ln?="."""
    # Letters written directly, against the standard, are UTF-8 in almost all emails.
    value = value.encode(errors="surrogateescape").decode(errors="replace")
    parts = (
        part if isinstance(part, str) else decode_text(part, charset or "utf-8")
        for part, charset in decode_header(value)
    )
    return " ".join("".join(parts).split())


def _body(message: EmailMessage, kind: str) -> str:
    part = message.get_body((kind,))
    data = part.get_payload(decode=True) if part is not None else None
    if part is None or not isinstance(data, bytes):
        return ""
    charset = part.get_content_charset()
    return decode_text(data, charset) if charset else decode_html(data)


@dataclass(frozen=True)
class Email:
    subject: str
    # The name, type and content of each attachment that can be read, without pictures.
    files: list[tuple[str, str, bytes]]


def open_email(data: bytes) -> Email:
    """Raise UnreadableFile if this is not an email."""
    try:
        message = message_from_bytes(data, policy=_EMAIL_POLICY)
        files: list[tuple[str, str, bytes]] = []
        for part in message.iter_attachments():
            name = _header_text(part.get_filename() or "")
            kind = KINDS.get(PurePosixPath(name).suffix.lower())
            # Most pictures in emails are logos and signatures.
            if kind and kind != "picture" and len(files) < MAX_ATTACHMENTS:
                content = part.get_payload(decode=True)
                if isinstance(content, bytes) and content:
                    files.append((name, kind, content))
        return Email(_header_text(message["Subject"] or ""), files)
    except Exception as error:  # The standard library raises many types for damaged emails
        raise UnreadableFile("This email is damaged and cannot be read.") from error


def _read_email(path: Path) -> Iterator[Block]:
    """Return the subject, people, date and text of an email, and the names of its attachments."""
    try:
        message = message_from_bytes(path.read_bytes(), policy=_EMAIL_POLICY)
        if not any(message[name] for name in ("From", "Subject", "Date")):
            raise UnreadableFile("This is not a saved email.")
        if subject := _header_text(message["Subject"] or ""):
            yield Block(subject + "\n", heading=True, level=1)
        for name in ("From", "To", "Cc", "Date"):
            if message[name]:
                yield Block(f"{name}: {_header_text(message[name])}\n")
        names = [part.get_filename() for part in message.iter_attachments()]
        if found := ", ".join(_header_text(name) for name in names if name):
            yield Block(f"Attachments: {found}\n")
        if (text := _body(message, "plain")).strip():
            yield from (Block(line) for line in io.StringIO(text, newline=None))
        else:
            yield from _page_blocks(_web_page(_body(message, "html")))
    except UnreadableFile:
        raise
    except Exception as error:  # The standard library raises many types for damaged emails
        raise UnreadableFile("This email is damaged and cannot be read.") from error
