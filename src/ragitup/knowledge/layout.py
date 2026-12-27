"""Reads PDFs with Docling, which recognizes headings, columns and tables.

Docling needs about 2.5 GB of memory and runs native code on files from anywhere. It therefore
runs as a program of its own for each file:
python -m ragitup.knowledge.layout <PDF> <result> <first page> <last page>
"""

import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from docling_core.types.doc.items.table.table_data import TableCell

logger = logging.getLogger(__name__)

# Left, top, right and bottom, counted from the top left of the page.
Box = tuple[float, float, float, float]

THREADS = 4
START_SECONDS = 120
# Usually 1 to 5. More for slow computers and full pages.
SECONDS_PER_PAGE = 20
# Files are read one at a time, so a very long one must not block the others for days.
MAX_SECONDS = 2 * 60 * 60
# Twice as much as the longest text that is allowed.
MAX_RESULT_BYTES = 100 * 1024 * 1024
# The program gets no other variables, so it never sees a password or key.
_VARIABLES = {
    *("PATH", "HOME", "TMPDIR", "SYSTEMROOT", "USERPROFILE", "LOCALAPPDATA", "TEMP", "TMP"),
    *("DOCLING_ARTIFACTS_PATH", "HF_HOME", "HF_HUB_OFFLINE"),
}


class LayoutError(Exception):
    """The PDF could not be read this way. The message is shown to the person who uploaded it."""


def read_layout(path: Path, first: int, last: int) -> list[dict[str, Any]]:
    """Return the paragraphs, headings and table rows of some pages in reading order."""
    seconds = START_SECONDS + SECONDS_PER_PAGE * (last - first + 1)
    with tempfile.TemporaryDirectory() as folder:
        result = Path(folder) / "blocks.json"
        try:
            done = subprocess.run(  # noqa: S603
                [sys.executable, "-m", __name__, str(path), str(result), str(first), str(last)],
                env={name: value for name, value in os.environ.items() if name in _VARIABLES},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=min(seconds, MAX_SECONDS),
            )
        except subprocess.TimeoutExpired as error:
            raise LayoutError(
                "Reading this PDF took too long. Choose the fast PDF reader in the settings."
            ) from error
        if done.returncode != 0:
            # Only the last line, because others could contain text of the document.
            reason = done.stderr.decode(errors="replace").strip().rpartition("\n")[2]
            logger.warning("Docling ended with %s: %s", done.returncode, reason[:200])
            raise LayoutError(
                "The thorough PDF reader stopped. It needs about 3 GB of free memory. Try again,"
                " or choose the fast PDF reader in the settings."
            )
        if result.stat().st_size > MAX_RESULT_BYTES:
            raise LayoutError("This file is too long. Split it into smaller files.")
        blocks: list[dict[str, Any]] = json.loads(result.read_text(encoding="utf-8"))
        return blocks


def _convert(path: Path, first: int, last: int) -> list[dict[str, Any]]:
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling_core.types.doc.items.node import DocItem
    from docling_core.types.doc.items.table.table import TableItem
    from docling_core.types.doc.items.text import SectionHeaderItem, TextItem
    from docling_core.types.doc.labels import DocItemLabel

    options = PdfPipelineOptions(
        do_ocr=False,
        accelerator_options=AcceleratorOptions(num_threads=THREADS, device=AcceleratorDevice.CPU),
    )
    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )
    document = converter.convert(path, page_range=(first, last)).document
    blocks: list[dict[str, Any]] = []
    tables = 0
    pages: dict[int, list[DocItem]] = {}
    # Text in pictures is kept, because diagrams and slides often have important words in them.
    for item, _ in document.iterate_items(traverse_pictures=True):
        if isinstance(item, DocItem) and item.prov:
            pages.setdefault(item.prov[0].page_no, []).append(item)
    ordered = []
    for page, items in pages.items():
        size = document.pages[page].size
        found = [item.prov[0].bbox.to_top_left_origin(size.height) for item in items]
        boxes = [(box.l, box.t, box.r, box.b) for box in found]
        ordered += [(page, items[n]) for n in reading_order(boxes, size.width)]
    for page, item in ordered:
        if isinstance(item, TableItem):
            tables += 1
            rows = _rows(item.data.grid)
            contents = item.label == DocItemLabel.DOCUMENT_INDEX
            row = {"table": tables, "page": page, "contents": contents}
            blocks += [{"cells": cells, **row} for cells in rows]
        elif isinstance(item, TextItem) and item.text.strip():
            in_picture = item.parent is not None and item.parent.cref.startswith("#/pictures/")
            heading = isinstance(item, SectionHeaderItem) and not in_picture
            blocks.append({"text": item.text, "heading": heading, "page": page})
    return blocks


def reading_order(boxes: list[Box], width: float) -> list[int]:
    """Return the positions of the items of a page in the order in which a person reads them.

    Docling puts a centered line after the text below it if that text starts further left, for
    example a title above a short heading. An item with nothing beside it therefore divides the
    page here, if it is centered to within a tenth of the width. Between two of these, the order
    of Docling stays.
    """

    def beside(one: Box, other: Box) -> bool:
        shared = min(one[3], other[3]) - max(one[1], other[1])
        return shared > min(one[3] - one[1], other[3] - other[1]) / 2

    dividers = [
        (box[1] + box[3]) / 2
        for n, box in enumerate(boxes)
        if abs(box[0] + box[2] - width) < width / 5
        and not any(beside(box, other) for m, other in enumerate(boxes) if m != n)
    ]

    def place(n: int) -> int:
        middle = (boxes[n][1] + boxes[n][3]) / 2
        return sum(y < middle for y in dividers) + sum(y <= middle for y in dividers)

    return sorted(range(len(boxes)), key=place)


def _rows(grid: "list[list[TableCell]]") -> list[list[tuple[int, str]]]:
    """Return each row as pairs of a column and its text, with a merged cell only once.

    Several rows of column names become one.
    """
    names: dict[int, list[str]] = {}
    rows: list[list[tuple[int, str]]] = []
    for cells in grid:
        if not rows and cells and any(cell.column_header for cell in cells):
            for column, cell in enumerate(cells):
                words = names.setdefault(column, [])
                if cell.text.strip() and cell.text.strip() not in words:
                    words.append(cell.text.strip())
            continue
        rows.append(
            [
                (column, " ".join(cell.text.split()))
                for column, cell in enumerate(cells)
                if cell.start_col_offset_idx == column
            ]
        )
    if names:
        rows.insert(0, [(column, " ".join(words)) for column, words in names.items()])
    return rows


def main() -> None:
    source, result = map(Path, sys.argv[1:3])
    first, last = map(int, sys.argv[3:])
    if sys.platform != "win32":
        os.nice(10)  # The pages of the app come first.
    try:
        blocks = _convert(source, first, last)
    except Exception as error:
        sys.exit(type(error).__name__)
    result.write_text(json.dumps(blocks), encoding="utf-8")


if __name__ == "__main__":
    main()
