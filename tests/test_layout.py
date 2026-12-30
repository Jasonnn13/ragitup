"""These tests run the real Docling, which downloads its models if it does not find them."""

import io
import json
import pickle
import re
import subprocess
from pathlib import Path
from typing import Any

import pypdfium2  # type: ignore[import-untyped]
import pytest
import torch
from PIL import Image
from pypdf import PdfReader, PdfWriter

from ragitup.knowledge import layout, parsing
from ragitup.knowledge.layout import Box, LayoutError, read_layout, read_scans, reading_order
from ragitup.knowledge.parsing import Place, read_blocks
from ragitup.knowledge.weights import load_weights
from tests.test_parsing import pdf, pdf_with_text

LEFT = """Every employee has twenty five days
of paid leave in each calendar year.
Ask your manager at least two weeks
before the first day of your leave.
Unused days move to the next year,
but they end on the last day of March.
Leave during the first three months
needs the approval of the director."""
RIGHT = """Tell the office before nine in the
morning if you are too sick to work.
From the third day on, the office
needs a letter from your doctor.
You receive your full pay for the
first six weeks of an illness.
After that, your health insurance
pays a part of your usual income."""
TABLE = [["City", "Hotel limit", "Meal limit"], ["Bonn", "120 euros", "30 euros"]]
TABLE += [["Paris", "180 euros", "45 euros"], ["Oslo", "210 euros", "60 euros"]]


def write(x: int, y: int, text: str, size: int = 10, font: str = "F1") -> str:
    lines = " T* ".join(f"({line}) Tj" for line in text.split("\n"))
    return f"BT /{font} {size} Tf {size + 3} TL {x} {y} Td {lines} ET\n"


def handbook() -> str:
    page = write(230, 730, "Staff Handbook", 20, "F2")
    # The right column comes first in the file, as in many PDFs.
    page += write(320, 500, "3 Sick days", 14, "F2") + write(320, 475, RIGHT)
    page += write(60, 500, "2 Vacation", 14, "F2") + write(60, 475, LEFT)
    page += write(60, 680, "1 Travel costs", 14, "F2")
    page += write(60, 655, "The company pays for hotels and meals up to these limits for each day.")
    for n, row in enumerate(TABLE):
        for column, text in enumerate(row):
            page += write(70 + 160 * column, 615 - 22 * n, text, 10, "F1" if n else "F2")
    for n in range(5):
        page += f"60 {630 - 22 * n} m 540 {630 - 22 * n} l S\n"
    for n in range(4):
        page += f"{60 + 160 * n} 630 m {60 + 160 * n} 542 l S\n"
    return page


def test_headings_columns_and_tables_are_recognized(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(pdf(handbook()))
    blocks = read_layout(path, 1, 1)
    headings = [block["text"] for block in blocks if block.get("heading")]
    assert headings == ["Staff Handbook", "1 Travel costs", "2 Vacation", "3 Sick days"]
    text = " ".join(block.get("text", "") for block in blocks)
    order = ["2 Vacation", "Every employee", "director", "3 Sick days", "Tell the office", "usual"]
    assert sorted(order, key=text.index) == order
    rows = [[text for _, text in block["cells"]] for block in blocks if "cells" in block]
    assert rows == TABLE
    assert {block["page"] for block in blocks} == {1}


def test_centered_lines_come_before_the_text_below_them() -> None:
    # In points from the left and the top of a page that is 600 wide.
    title, article = (200, 40, 400, 60), (50, 80, 100, 90)
    left, right = (50, 100, 290, 300), (310, 80, 550, 300)
    chapter, below = (250, 320, 350, 330), (50, 340, 550, 400)
    boxes: list[Box] = [article, left, right, below, chapter, title]
    order = [boxes[n] for n in reading_order(boxes, 600)]
    assert order == [title, article, left, right, chapter, below]


def test_a_sidebar_stays_apart() -> None:
    sidebar, more = (30, 50, 170, 100), (30, 300, 170, 400)
    main, last = (200, 50, 570, 280), (200, 420, 570, 600)
    boxes: list[Box] = [sidebar, more, main, last]
    assert reading_order(boxes, 600) == [0, 1, 2, 3]


def test_a_crash_is_explained(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"not a pdf")
    with pytest.raises(LayoutError, match="3 GB of free memory"):
        read_layout(path, 1, 1)


def test_a_slow_file_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(layout, "START_SECONDS", 0.1)
    monkeypatch.setattr(layout, "SECONDS_PER_PAGE", 0)
    path = tmp_path / "file"
    path.write_bytes(pdf_with_text("Refunds take 14 days"))
    with pytest.raises(LayoutError, match="took too long"):
        read_layout(path, 1, 1)


def test_a_result_that_is_too_large_is_not_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        Path(command[-1]).write_text(json.dumps([{"text": "long"}]))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(layout, "MAX_RESULT_BYTES", 10)
    with pytest.raises(LayoutError, match="too long"):
        read_layout(tmp_path / "file", 1, 1)


def test_the_program_does_not_get_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}

    def run(
        command: list[str], env: dict[str, str], **_: Any
    ) -> subprocess.CompletedProcess[bytes]:
        seen.update(env)
        Path(command[-1]).write_text(json.dumps([]))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("RAGITUP_SECRET_KEY", "secret")
    monkeypatch.setenv("PGPASSWORD", "secret")
    assert read_layout(tmp_path / "file", 1, 1) == []
    assert "PATH" in seen
    assert "secret" not in seen.values()


def photo(page: str) -> Image.Image:
    """Return a drawing as a scanner sees it, with 200 dots per inch."""
    picture: Image.Image = pypdfium2.PdfDocument(pdf(page))[0].render(scale=200 / 72).to_pil()
    return picture.convert("L")


def joined(*parts: bytes | Image.Image) -> bytes:
    writer = PdfWriter()
    for part in parts:
        if isinstance(part, Image.Image):
            buffer = io.BytesIO()
            part.save(buffer, "PDF", resolution=200)
            part = buffer.getvalue()
        writer.append(PdfReader(io.BytesIO(part)))
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()


def share_of_words(found: str, original: str) -> float:
    words = re.findall(r"\w+", original)
    return sum(word in set(re.findall(r"\w+", found)) for word in words) / len(words)


def test_scanned_pages_give_nearly_the_same_text(tmp_path: Path) -> None:
    path = tmp_path / "file"
    sideways = photo(write(60, 700, RIGHT, 12)).rotate(90, expand=True)
    typed = pdf_with_text("Refunds take 14 days")
    path.write_bytes(joined(photo(handbook()), typed, pdf(""), sideways))
    blocks = read_blocks(path, "pdf", scans=True)
    pages = {n: "".join(block.text for block in blocks if block.page == n) for n in range(1, 5)}
    table = " ".join(" ".join(row) for row in TABLE)
    assert share_of_words(pages[1], f"Staff Handbook {LEFT} {RIGHT} {table}") > 0.95
    assert pages[1].index("Every employee") < pages[1].index("Tell the office")
    assert pages[2].strip() == "Refunds take 14 days"
    assert not pages[3].strip()
    assert share_of_words(pages[4], RIGHT) > 0.95
    assert [block.page for block in blocks] == sorted(block.page for block in blocks)


def diagram() -> str:
    """Return a page with text, a drawing without any text, and its caption."""
    page = write(60, 740, LEFT) + write(60, 230, RIGHT)
    for x, y in (100, 560), (400, 560), (250, 420):
        page += f"0.2 0.5 0.7 rg {x} {y} 100 50 re f\n"
    page += "3 w 200 585 m 400 585 l S 300 470 m 300 585 l S\n"
    return page + write(200, 385, "Figure 1: How the parts are connected")


@pytest.mark.parametrize("scans", [False, True])
def test_drawing_without_text_is_located(
    tmp_path: Path, scans: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parsing, "read_layout", read_layout)
    path = tmp_path / "file"
    path.write_bytes(joined(photo(diagram())) if scans else pdf(diagram()))
    places: list[Place] = []
    read_blocks(path, "pdf", thorough=True, scans=scans, places=places)
    [place] = places
    left, top, right, bottom = place.box
    assert (place.page, place.about) == (1, "Figure 1: How the parts are connected")
    # The drawing goes from 100 to 500 points and from 182 to 372 on a page of 612 by 792.
    assert (left, right) == pytest.approx((100 / 612, 500 / 612), abs=0.05)
    assert (top, bottom) == pytest.approx((182 / 792, 372 / 792), abs=0.05)


def test_photo_is_read(tmp_path: Path) -> None:
    path = tmp_path / "file"
    first, second = photo(write(60, 700, LEFT, 12)), photo(write(60, 700, RIGHT, 12))
    first.save(path, "TIFF", save_all=True, append_images=[second])
    blocks = read_blocks(path, "picture")
    for page, text in (1, LEFT), (2, RIGHT):
        found = " ".join(block.text for block in blocks if block.page == page)
        assert share_of_words(found, text) > 0.95


def test_picture_is_turned_upright_and_gets_a_white_background(tmp_path: Path) -> None:
    source, target = tmp_path / "picture", tmp_path / "picture.pdf"
    exif = Image.Exif()
    exif[0x0112] = 6  # Phones save photos lying on their side with this note.
    Image.new("RGBA", (400, 200)).save(source, "PNG", exif=exif)
    layout._as_pdf(source, target)
    page = pypdfium2.PdfDocument(target)[0]
    assert page.get_size() == pytest.approx((396, 792), abs=1)
    assert page.render().to_pil().convert("L").getextrema() == (255, 255)


@pytest.mark.parametrize("content", [b"not a picture", b"\x89PNG\r\n\x1a\n", b"%!PS-Adobe-3.0"])
def test_damaged_picture_is_explained(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "file"
    path.write_bytes(content)
    with pytest.raises(LayoutError, match="picture is damaged"):
        read_scans(path, [])


def test_neighboring_scanned_pages_are_read_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs: list[dict[str, Any]] = []

    def run(
        command: list[str], input: bytes, timeout: float, **_: Any
    ) -> subprocess.CompletedProcess[bytes]:
        jobs.append({**json.loads(input), "timeout": timeout})
        Path(command[-1]).write_text("[]")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    read_scans(tmp_path / "file", [1, 2, 3, 7, 9, 10])
    assert jobs[0]["ranges"] == [[1, 3], [7, 7], [9, 10]]
    assert jobs[0]["timeout"] == 120 + 6 * 60


class RunsCode:
    def __reduce__(self) -> tuple[Any, ...]:
        return exec, ("raise SystemExit",)


@pytest.mark.parametrize("new_format", [True, False])
def test_model_file_with_code_is_refused(tmp_path: Path, new_format: bool) -> None:
    path = tmp_path / "model.pth"
    weights = {"layer": torch.ones(2, 2)}
    torch.save(weights, path, _use_new_zipfile_serialization=new_format)
    assert torch.equal(load_weights(path)["layer"], weights["layer"])
    torch.save({"layer": RunsCode()}, path, _use_new_zipfile_serialization=new_format)
    with pytest.raises(pickle.UnpicklingError, match="not allowed"):
        load_weights(path)
