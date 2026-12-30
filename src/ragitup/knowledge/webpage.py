"""Takes the readable text out of a web page."""

import codecs
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from itertools import groupby
from typing import NamedTuple

# Repeated on every page of a website, or not text for readers.
SKIPPED = {
    "aside", "button", "dialog", "footer", "header", "iframe", "nav", "noscript", "script",
    "select", "style", "svg", "template",
}  # fmt: skip
# Inside the main part of a page, these hold its own heading and closing words.
KEPT_IN_MAIN = {"aside", "footer", "header"}
INLINE = {
    "a", "abbr", "b", "cite", "code", "del", "em", "font", "i", "img", "ins", "kbd", "label",
    "mark", "q", "s", "samp", "small", "span", "strong", "sub", "sup", "time", "u", "var", "wbr",
}  # fmt: skip
# Python knows many more, and some of those are very slow for long texts.
_WEB_ENCODING = re.compile(
    r"utf-8|utf-16(-[lb]e)?|ascii|iso8859-\d+|cp125\d|cp874|cp949|koi8-[ru]|mac-roman"
    r"|shift_jis|euc_jp|euc_kr|iso2022_jp|gb2312|gbk|gb18030|big5"
)


TOO_LONG = "This web page is too long. Split it into smaller files."
# Pieces of text between two tags, and table cells. Each one needs memory and time.
MAX_PIECES = 2_000_000
MAX_LINKS = 10_000
MAX_ADDRESS = 2000


class BrokenWebPage(Exception):
    """The page cannot be read. The message is shown on the page."""


@dataclass(frozen=True, slots=True)
class Line:
    """A line of text, a heading with its level, or a row of a table."""

    text: str
    level: int = 0
    table: int = 0
    # The column and text of each cell, unless they are the parts of the text between tabs.
    cells: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True, slots=True, eq=False)
class _Cell:
    table: int
    row: int
    columns: int
    rows: int


@dataclass(slots=True)
class _Table:
    number: int
    row: int = 0
    # Of the current row.
    cells: int = 0
    cell: _Cell | None = None


class _Piece(NamedTuple):
    text: str
    level: int
    cell: _Cell | None


@dataclass(frozen=True)
class WebPage:
    title: str
    text: str
    # As they are written in the page, also those of its menus. They start from the base.
    links: list[str]
    base: str
    _pieces: list[_Piece]
    # The tables with data. The others only arrange the page, which is common in emails.
    _tables: set[int]

    def lines(self) -> Iterator[Line]:
        """Return the text with its headings and tables. Raise BrokenWebPage if it is too long."""

        def row_of(piece: _Piece) -> tuple[int, int] | None:
            cell = piece.cell
            return (cell.table, cell.row) if cell and cell.table in self._tables else None

        table = count = 0
        above: dict[int, tuple[int, int, str]] = {}
        for row, group in groupby(self._pieces, key=row_of):
            if row is None:
                yield from _text_lines(group)
                continue
            if row[0] != table:
                table, above = row[0], {}
            cells = _placed(group, above)
            count += len(cells)
            if count > MAX_PIECES:
                raise BrokenWebPage(TOO_LONG)
            if any(text for _, text in cells):
                merged = cells[-1][0] != len(cells) - 1
                text = "\t".join(text for _, text in cells)
                yield Line(text, table=table, cells=tuple(cells) if merged else ())


def decode_html(data: bytes, content_type: str = "") -> str:
    """Decode a page with the encoding that the server or the page itself states."""
    pattern = r"""charset=["']?([\w-]+)"""
    start = data[:2048].decode("latin-1")
    found = re.search(pattern, content_type, re.I) or re.search(pattern, start, re.I)
    return decode_text(data, found[1] if found else "utf-8")


def decode_text(data: bytes, encoding: str) -> str:
    """Decode text, as UTF-8 if the encoding is not one of the web."""
    try:
        name = codecs.lookup(encoding).name
    except LookupError:
        name = "utf-8"
    return data.decode(name if _WEB_ENCODING.fullmatch(name) else "utf-8", errors="replace")


def read_html(html: str) -> WebPage:
    reader = _Reader()
    try:
        reader.feed(html)
        reader.close()
    except AssertionError as error:  # Raised by the standard library for some broken markup.
        raise BrokenWebPage("This web page is damaged and cannot be read.") from error
    pieces = reader.main if _tidy(reader.main) else reader.body
    title = " ".join("".join(reader.title).split())
    tables = reader.wide - reader.nesting
    return WebPage(title, _tidy(pieces), reader.links, reader.base, pieces, tables)


def _tidy(pieces: list[_Piece]) -> str:
    text = "".join(piece.text for piece in pieces)
    lines = (re.sub(r"[^\S\t]+", " ", line).strip() for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def _text_lines(pieces: Iterable[_Piece]) -> Iterator[Line]:
    words: list[str] = []
    level = 0
    for piece in pieces:
        for number, text in enumerate(piece.text.split("\n")):
            if number:
                if line := " ".join("".join(words).split()):
                    yield Line(line, level)
                words, level = [], 0
            words.append(text)
            if text.strip():
                level = level or piece.level
    if line := " ".join("".join(words).split()):
        yield Line(line, level)


def _placed(
    pieces: Iterable[_Piece], above: dict[int, tuple[int, int, str]]
) -> list[tuple[int, str]]:
    """Return a cell merged over columns once, and a cell merged over rows on each row.

    above has the cells that reach into this row: for how many rows, their columns and text.
    """
    placed: list[tuple[int, str]] = []
    column = 0

    def add_from_above() -> None:
        nonlocal column
        while column in above:
            rows, columns, text = above.pop(column)
            if rows > 1:
                above[column] = (rows - 1, columns, text)
            placed.append((column, text))
            column += columns

    for cell, parts in groupby(pieces, key=lambda piece: piece.cell):
        add_from_above()
        text = " ".join("".join(part.text for part in parts).split())
        placed.append((column, text))
        if cell and cell.rows > 1:
            above[column] = (cell.rows - 1, cell.columns, text)
        column += cell.columns if cell else 1
    add_from_above()
    return placed


def _span(attrs: list[tuple[str, str | None]], name: str) -> int:
    """Return how many rows or columns a cell covers. Browsers have a similar limit."""
    value = dict(attrs).get(name) or ""
    return min(max(int(value), 1), 1000) if re.fullmatch(r"[0-9]{1,5}", value) else 1


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title: list[str] = []
        self.links: list[str] = []
        self.base = ""
        self.body: list[_Piece] = []
        self.main: list[_Piece] = []
        # The numbers of tables with several columns, and of tables around another one.
        self.wide: set[int] = set()
        self.nesting: set[int] = set()
        self._tables: list[_Table] = []
        self._table_count = 0
        self._level = 0
        self._skipping: list[str] = []
        self._in_title = False
        self._in_main = False
        self._preformatted = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"a", "area", "base"}:
            self._add_link(tag, dict(attrs))
        if tag == "title":
            # Pictures can have titles too, so only the first one counts.
            self._in_title = not self.title
        elif tag in SKIPPED and not (self._in_main and tag in KEPT_IN_MAIN):
            self._skipping.append(tag)
        elif tag == "main" and not self._skipping:
            self._in_main = True
        elif tag == "pre":
            self._preformatted = True
        elif tag == "table":
            self.nesting.update(table.number for table in self._tables[-1:])
            self._table_count += 1
            self._tables.append(_Table(self._table_count))
        elif self._tables and tag in {"tr", "td", "th"}:
            self._start_row_or_cell(tag, attrs)
        elif re.fullmatch("h[1-6]", tag):
            self._level = int(tag[1])
        if tag not in INLINE and tag not in {"td", "th"}:
            self._add("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in self._skipping:
            while self._skipping.pop() != tag:
                pass
        elif tag == "main":
            self._in_main = False
        elif tag == "pre":
            self._preformatted = False
        elif tag == "table" and self._tables:
            self._tables.pop()
        elif re.fullmatch("h[1-6]", tag):
            self._level = 0
        if tag in {"td", "th"}:
            self._add("\t")
            if self._tables:
                self._tables[-1].cell = None
        elif tag not in INLINE:
            self._add("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title.append(data)
        else:
            self._add(data if self._preformatted else re.sub(r"\s+", " ", data))

    def _add_link(self, tag: str, attrs: dict[str, str | None]) -> None:
        address = attrs.get("href") or ""
        if len(address) > MAX_ADDRESS:
            return
        if tag == "base":
            self.base = self.base or address
        elif address and "nofollow" not in (attrs.get("rel") or "") and len(self.links) < MAX_LINKS:
            self.links.append(address)

    def _start_row_or_cell(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        table = self._tables[-1]
        table.cell = None
        if tag == "tr":
            table.row += 1
            table.cells = 0
            return
        table.cells += 1
        if table.cells > 1:
            self.wide.add(table.number)
        columns, rows = _span(attrs, "colspan"), _span(attrs, "rowspan")
        table.cell = _Cell(table.number, table.row, columns, rows)
        self._add("")  # So a cell without text has a place too.

    def _add(self, text: str) -> None:
        if not self._skipping:
            pieces = self.main if self._in_main else self.body
            if len(pieces) >= MAX_PIECES:
                raise BrokenWebPage(TOO_LONG)
            pieces.append(
                _Piece(text, self._level, self._tables[-1].cell if self._tables else None)
            )
