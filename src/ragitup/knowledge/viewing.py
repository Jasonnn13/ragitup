"""Prepares files for the viewer beside their passages.

A file can contain scripts that would act for the person signed in. So only PDFs and pictures are
shown as they are. Of all other files, the viewer gets the text, headings and tables.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from ragitup.knowledge.parsing import Block, each_block
from ragitup.knowledge.pictures import PicturesError, as_jpeg, find_pictures

MAX_BLOCKS = 5_000
MAX_CHARACTERS = 500_000
MAX_SCANS = 10
# The first bytes of the pictures that every browser can show.
_PICTURES = {
    b"\x89PNG": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"RIFF": "image/webp",
    b"BM": "image/bmp",
}


@dataclass
class Part:
    """A heading, paragraph, table or the beginning of a slide."""

    kind: str
    text: str = ""
    level: int = 0
    # The column and text of each cell of a table.
    cells: list[tuple[tuple[int, str], ...]] = field(default_factory=list)
    # The text of each cell, and how many columns it covers.
    rows: list[list[tuple[str, int]]] = field(default_factory=list)


def read_parts(path: Path, kind: str) -> tuple[list[Part], bool]:
    """Return what is at the beginning of a file, and whether there is more."""
    more = False

    def beginning() -> Iterator[Block]:
        nonlocal more
        length = 0
        for count, block in enumerate(each_block(path, kind), 1):
            length += len(block.text)
            if count > MAX_BLOCKS or length > MAX_CHARACTERS:
                more = True
                return
            yield block

    parts = list(_parts(beginning(), kind))
    for part in parts:
        width = max((column for row in part.cells for column, _ in row), default=0) + 1
        # A short row of a sheet has empty cells at its end, which are not read.
        merged = kind not in {"csv", "xlsx"}
        part.rows = [_spans(row, width if merged else len(row)) for row in part.cells]
    return parts, more


def _parts(blocks: Iterable[Block], kind: str) -> Iterator[Part]:
    part: Part | None = None
    page = table = 0
    for block in blocks:
        if block.page != page:
            page = block.page
            part = None
            yield Part("slide", str(page))
        if block.table:
            if part is None or part.kind != "table" or block.table != table:
                part = Part("table")
                yield part
            table = block.table
            part.cells.append(block.cells)
        elif not block.text.strip():
            part = None
        elif block.heading:
            part = None
            # The signs of Markdown say only that this is a heading.
            text = block.text.lstrip("# ") if kind == "txt" else block.text
            yield Part("heading", text.strip(), block.level or 1)
        elif kind == "txt" and part is not None and part.kind == "text":
            part.text += block.text
        else:
            part = Part("text", block.text)
            yield part


def _spans(cells: tuple[tuple[int, str], ...], width: int) -> list[tuple[str, int]]:
    """Return how far each cell reaches: to the next one, or to the end of the table."""
    ends = [*(column for column, _ in cells[1:]), width]
    return [(text, end - column) for (column, text), end in zip(cells, ends, strict=True)]


def read_picture(path: Path) -> tuple[bytes, str]:
    """Return a picture that browsers can show, and its type.

    They cannot show TIFF files. The pages of these are put below each other.
    """
    with path.open("rb") as file:
        start = file.read(4)
    for sign, media_type in _PICTURES.items():
        if start.startswith(sign):
            return path.read_bytes(), media_type
    from PIL import Image

    found = find_pictures(path, "picture", [], MAX_SCANS).pictures
    if not found:
        raise PicturesError
    pages = [Image.open(BytesIO(picture.data)) for picture in found]
    whole = Image.new("RGB", (max(p.width for p in pages), sum(p.height for p in pages)), "white")
    top = 0
    for page in pages:
        whole.paste(page, (0, top))
        top += page.height
    return as_jpeg(whole), "image/jpeg"
