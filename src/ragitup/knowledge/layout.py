"""Reads PDFs and pictures with Docling, which recognizes headings, columns, tables and scans.

Docling needs about 2.5 GB of memory and runs native code on files from anywhere. It therefore
runs as a program of its own for each file, and is told what to do on its standard input:
python -m ragitup.knowledge.layout <file> <result>
"""

import json
import logging
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from docling_core.types.doc.document import DoclingDocument
    from docling_core.types.doc.items.node import DocItem
    from docling_core.types.doc.items.table.table_data import TableCell
    from PIL.Image import Image

logger = logging.getLogger(__name__)

# Left, top, right and bottom, counted from the top left of the page.
Box = tuple[float, float, float, float]

THREADS = 4
START_SECONDS = 120
# Usually 1 to 5. More for slow computers and full pages.
SECONDS_PER_PAGE = 20
SECONDS_PER_SCAN = 60
# Most scanners and fax programs save several pages in one TIFF file.
MAX_PICTURES = 100
# Enough for small print on a full page.
MAX_PICTURE_SIZE = (3000, 3000)
PICTURE_FORMATS = ("PNG", "JPEG", "WEBP", "TIFF", "BMP")
UNREADABLE_PICTURE = 3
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
    """The file could not be read this way. The message is shown to the person who uploaded it."""


def safe_variables() -> dict[str, str]:
    """Return the environment for a program that reads files from anywhere."""
    return {name: value for name, value in os.environ.items() if name in _VARIABLES}


def read_layout(path: Path, first: int, last: int) -> list[dict[str, Any]]:
    """Return the paragraphs, headings, table rows and places of pictures in reading order."""
    job = {"ranges": [(first, last)], "scans": False, "picture": False}
    try:
        return _run(path, job, SECONDS_PER_PAGE * (last - first + 1))
    except subprocess.TimeoutExpired as error:
        raise LayoutError(
            "Reading this PDF took too long. Choose the fast PDF reader in the settings."
        ) from error
    except subprocess.CalledProcessError as error:
        raise LayoutError(
            "The thorough PDF reader stopped. It needs about 3 GB of free memory. Try again,"
            " or choose the fast PDF reader in the settings."
        ) from error


def read_scans(path: Path, pages: list[int]) -> list[dict[str, Any]]:
    """Return the same for scanned pages of a PDF, or for a picture if there are no pages."""
    ranges: list[tuple[int, int]] = []
    for page in pages:
        if ranges and ranges[-1][1] == page - 1:
            ranges[-1] = (ranges[-1][0], page)
        else:
            ranges.append((page, page))
    job = {"ranges": ranges or [(1, MAX_PICTURES)], "scans": True, "picture": not pages}
    try:
        return _run(path, job, SECONDS_PER_SCAN * (len(pages) or MAX_PICTURES))
    except subprocess.TimeoutExpired as error:
        raise LayoutError(
            "Reading the scanned pages took too long. Split the file into smaller ones."
        ) from error
    except subprocess.CalledProcessError as error:
        if error.returncode == UNREADABLE_PICTURE:
            raise LayoutError("This picture is damaged or too large.") from error
        hint = ", or turn off “Read scanned pages” in the settings." if pages else "."
        raise LayoutError(
            "The reader for scans stopped. It needs about 3 GB of free memory. Try again" + hint
        ) from error


def _run(path: Path, job: dict[str, Any], seconds: float) -> list[dict[str, Any]]:
    with tempfile.TemporaryDirectory() as folder:
        result = Path(folder) / "blocks.json"
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-m", __name__, str(path), str(result)],
            env=safe_variables(),
            input=json.dumps(job).encode(),
            capture_output=True,
            timeout=min(START_SECONDS + seconds, MAX_SECONDS),
        )
        if done.returncode != 0:
            # Only the last line, because others could contain text of the document.
            reason = done.stderr.decode(errors="replace").strip().rpartition("\n")[2]
            logger.warning("Docling ended with %s: %s", done.returncode, reason[:200])
            done.check_returncode()
        if result.stat().st_size > MAX_RESULT_BYTES:
            raise LayoutError("This file is too long. Split it into smaller files.")
        blocks: list[dict[str, Any]] = json.loads(result.read_text(encoding="utf-8"))
        return blocks


def _convert(path: Path, ranges: list[list[int]], scans: bool) -> list[dict[str, Any]]:
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    if scans:
        _load_scan_models_safely()
    options = PdfPipelineOptions(
        do_ocr=scans,
        # Twice the 72 dots per inch of a PDF. Three times finds no more words, but is slower.
        ocr_options=RapidOcrOptions(backend="torch", scale=2, detect_orientation=True),
        accelerator_options=AcceleratorOptions(num_threads=THREADS, device=AcceleratorDevice.CPU),
    )
    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )
    blocks: list[dict[str, Any]] = []
    for first, last in ranges:
        tables = max((block.get("table", 0) for block in blocks), default=0)
        blocks += _blocks(converter.convert(path, page_range=(first, last)).document, tables)
    return blocks


def _load_scan_models_safely() -> None:
    from rapidocr.inference_engine.pytorch.networks import main as rapidocr

    from ragitup.knowledge.weights import load_weights

    rapidocr.torch = SimpleNamespace(load=load_weights)  # type: ignore[assignment, attr-defined]


def _blocks(document: "DoclingDocument", tables: int) -> list[dict[str, Any]]:
    """Return the text of a document. Its tables are counted on from the given number."""
    from docling_core.types.doc.items.node import DocItem
    from docling_core.types.doc.items.picture.picture import PictureItem
    from docling_core.types.doc.items.table.table import TableItem
    from docling_core.types.doc.items.text import SectionHeaderItem, TextItem
    from docling_core.types.doc.labels import DocItemLabel

    blocks: list[dict[str, Any]] = []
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
        elif isinstance(item, PictureItem) and not _in_picture(item):
            size = document.pages[page].size
            box = item.prov[0].bbox.to_top_left_origin(size.height)
            # As parts of the page, because other programs can measure it differently.
            place = [box.l / size.width, box.t / size.height]
            place += [box.r / size.width, box.b / size.height]
            blocks.append({"picture": place, "about": item.caption_text(document), "page": page})
        elif isinstance(item, TextItem) and item.text.strip():
            heading = isinstance(item, SectionHeaderItem) and not _in_picture(item)
            blocks.append({"text": item.text, "heading": heading, "page": page})
    return blocks


def _in_picture(item: "DocItem") -> bool:
    return item.parent is not None and item.parent.cref.startswith("#/pictures/")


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


def _as_pdf(picture: Path, target: Path) -> None:
    """Save a picture as pages of a usual size, which Docling reads best."""
    for number, page in enumerate(frames(picture, MAX_PICTURE_SIZE)):
        # So that the longer side is 11 inches, as on a letter.
        page.save(target, "PDF", append=number > 0, resolution=max(page.size) / 11)


def frames(picture: Path, size: tuple[int, int]) -> Iterator["Image"]:
    """Return the pages of a picture file. Only TIFF files have more than one."""
    from PIL import Image

    with Image.open(picture, formats=PICTURE_FORMATS) as source:
        # An animation in the other formats shows the same thing many times.
        count = getattr(source, "n_frames", 1) if source.format == "TIFF" else 1
        if count > MAX_PICTURES:
            raise ValueError(count)
        for number in range(count):
            source.seek(number)
            yield upright(source, size)


def upright(picture: "Image", size: tuple[int, int]) -> "Image":
    """Return a picture as it is meant to be seen, on white and within a size."""
    from PIL import Image, ImageOps

    frame = ImageOps.exif_transpose(picture).convert("RGBA")
    frame.thumbnail(size)
    page = Image.new("RGB", frame.size, "white")
    page.paste(frame, mask=frame)
    return page


def main() -> None:
    source, result = map(Path, sys.argv[1:])
    job = json.load(sys.stdin)
    if sys.platform != "win32":
        os.nice(10)  # The pages of the app come first.
    if job["picture"]:
        target = result.with_name("picture.pdf")
        try:
            _as_pdf(source, target)
        except Exception:  # Pillow raises many different types for damaged pictures
            sys.exit(UNREADABLE_PICTURE)
        source = target
    try:
        blocks = _convert(source, job["ranges"], job["scans"])
    except Exception as error:
        sys.exit(type(error).__name__)
    # A PDF can contain half a character, which could not be saved later.
    text = json.dumps(blocks, ensure_ascii=False)
    result.write_text(text, encoding="utf-8", errors="replace")


if __name__ == "__main__":
    main()
