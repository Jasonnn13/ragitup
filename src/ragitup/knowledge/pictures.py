"""Finds the pictures in files and saves them in a form that every picture model accepts.

This runs native code on files from anywhere. It is therefore a program of its own, like the
thorough PDF reader: python -m ragitup.knowledge.pictures <file> <folder>
"""

import hashlib
import json
import logging
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import astuple, dataclass
from functools import partial
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

from ragitup.knowledge import parsing
from ragitup.knowledge.layout import PICTURE_FORMATS, frames, safe_variables, upright
from ragitup.knowledge.parsing import Place

if TYPE_CHECKING:
    from PIL.Image import Image

logger = logging.getLogger(__name__)

SECONDS = 300
# Larger ones are made smaller by the providers anyway. In pixels.
MAX_SIDE = 1600
# Smaller ones are nearly always logos and icons. In pixels, and in points of a PDF page.
MIN_SIDE = 100
MIN_POINTS = 50
# A picture in a PDF is drawn with at most this many pixels for each point.
MAX_SCALE = 3
# Needs about 400 MB of memory.
MAX_PIXELS = 100_000_000
MAX_ABOUT = 200

# A picture that still has to be opened, its page, and the heading or caption that belongs to it.
_Found = tuple[Callable[[], "Image"], int, str]


@dataclass(frozen=True)
class Picture:
    """A picture as a JPEG file, with its page and the heading or caption that belongs to it."""

    data: bytes
    page: int
    about: str


@dataclass(frozen=True)
class Pictures:
    pictures: list[Picture]
    # Whether the file has more pictures than were wanted.
    more: bool = False
    # How many pictures are damaged or have an unusual format.
    unreadable: int = 0


class PicturesError(Exception):
    """The pictures of a file could not be read."""


def find_pictures(path: Path, kind: str, places: list[Place], limit: int) -> Pictures:
    """Return the first different pictures of a file. Those of a PDF are at the given places."""
    if kind not in _FINDERS or (kind == "pdf" and not places):
        return Pictures([])
    job = {"kind": kind, "places": [astuple(place) for place in places], "limit": limit}
    with tempfile.TemporaryDirectory() as folder:
        try:
            done = subprocess.run(  # noqa: S603
                [sys.executable, "-m", __name__, str(path), folder],
                env=safe_variables(),
                input=json.dumps(job).encode(),
                capture_output=True,
                timeout=SECONDS,
            )
        except subprocess.TimeoutExpired as error:
            raise PicturesError from error
        if done.returncode != 0:
            # Only the kind of error, because its text could contain some of the file.
            reason = done.stderr.decode(errors="replace").strip().rpartition("\n")[2]
            logger.warning(
                "Reading pictures ended with %s: %s", done.returncode, reason.partition(":")[0]
            )
            raise PicturesError
        result = json.loads((Path(folder) / "result.json").read_text(encoding="utf-8"))
        pictures = [
            Picture((Path(folder) / f"{n}.jpg").read_bytes(), page, about)
            for n, (page, about) in enumerate(result["pictures"])
        ]
    return Pictures(pictures, result["more"], result["unreadable"])


def as_jpeg(picture: "Image") -> bytes:
    target = BytesIO()
    picture.save(target, "JPEG", quality=85)
    return target.getvalue()


def open_picture(source: Path | BinaryIO) -> "Image":
    """Return a picture upright, on white and not too large. Raise an error if it is unusual."""
    from PIL import Image

    with Image.open(source, formats=(*PICTURE_FORMATS, "GIF")) as picture:
        if picture.width * picture.height > MAX_PIXELS:
            raise ValueError
        return upright(picture, (MAX_SIDE, MAX_SIDE))


def _from_file(path: Path, places: list[Place]) -> Iterator[_Found]:
    for number, page in enumerate(frames(path, (MAX_SIDE, MAX_SIDE)), 1):
        # Nearly all pictures are a single page, and it would be strange to number that.
        yield page.copy, number if number > 1 else 0, ""


def _from_word(path: Path, places: list[Place]) -> Iterator[_Found]:
    """Return the pictures in the text, each with the heading above it."""
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    document = parsing.open_word(path)
    heading = ""
    for element in document.element.body.iter(qn("w:p"), qn("a:blip")):
        if element.tag == qn("w:p"):
            paragraph = Paragraph(element, document)
            if parsing.heading_level(paragraph) and paragraph.text.strip():
                heading = paragraph.text
        elif name := element.get(qn("r:embed")):
            yield partial(_open_part, document.part.related_parts.get(name)), 0, heading


def _from_slides(path: Path, places: list[Place]) -> Iterator[_Found]:
    """Return the pictures on the slides that are shown, each with the title of its slide."""
    from pptx.shapes.picture import Picture as SlidePicture
    from pptx.shapes.placeholder import PlaceholderPicture

    for page, slide in parsing.shown_slides(path):
        for shape in parsing.shapes_of(slide.shapes):
            if isinstance(shape, SlidePicture | PlaceholderPicture):
                yield partial(_open_shape, shape), page, parsing.title_of(slide)


def _from_pdf(path: Path, places: list[Place]) -> Iterator[_Found]:
    import pypdfium2  # type: ignore[import-untyped]

    with pypdfium2.PdfDocument(path) as document:
        for place in places:
            page = document[place.page - 1]
            width, height = page.get_size()
            left, top, right, bottom = (min(max(part, 0), 1) for part in place.box)
            size = ((right - left) * width, (bottom - top) * height)
            if min(size) < MIN_POINTS:
                continue
            crop = (left * width, (1 - bottom) * height, (1 - right) * width, top * height)
            scale = min(MAX_SIDE / max(size), MAX_SCALE)
            yield partial(_draw, page, scale, crop), place.page, place.about


def _open_part(part: Any) -> "Image":
    return open_picture(BytesIO(part.blob))


def _open_shape(shape: Any) -> "Image":
    return open_picture(BytesIO(shape.image.blob))


def _draw(page: Any, scale: float, crop: tuple[float, ...]) -> "Image":
    drawn: Image = page.render(scale=scale, crop=crop).to_pil().convert("RGB")
    return drawn


_FINDERS = {
    "docx": _from_word,
    "pdf": _from_pdf,
    "picture": _from_file,
    "pptx": _from_slides,
}


def _save(found: Iterable[_Found], folder: Path, limit: int) -> dict[str, Any]:
    """Save the pictures that are different and large enough. Return what is known about them."""
    saved: list[tuple[int, str]] = []
    seen: set[bytes] = set()
    unreadable = 0
    for open_one, page, about in found:
        try:
            picture = open_one()
        except Exception:  # Pillow and PDFium raise many different types for damaged pictures
            unreadable += 1
            continue
        if min(picture.size) < MIN_SIDE:
            continue
        data = as_jpeg(picture)
        key = hashlib.sha256(data).digest()
        if key in seen:  # Such as a logo on each slide.
            continue
        if len(saved) == limit:
            return {"pictures": saved, "more": True, "unreadable": unreadable}
        seen.add(key)
        (folder / f"{len(saved)}.jpg").write_bytes(data)
        saved.append((page, " ".join(about.split())[:MAX_ABOUT]))
    return {"pictures": saved, "more": False, "unreadable": unreadable}


def main() -> None:
    source, folder = map(Path, sys.argv[1:])
    job = json.load(sys.stdin)
    if sys.platform != "win32":
        os.nice(10)  # The pages of the app come first.
    places = [Place(page, tuple(box), about) for page, box, about in job["places"]]
    try:
        result = _save(_FINDERS[job["kind"]](source, places), folder, job["limit"])
    except Exception as error:
        sys.exit(type(error).__name__)
    (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
