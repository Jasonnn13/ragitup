"""These tests run the real Docling, which downloads its models if it does not find them."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ragitup.knowledge import layout
from ragitup.knowledge.layout import Box, LayoutError, read_layout, reading_order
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
        Path(command[-3]).write_text(json.dumps([{"text": "long"}]))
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
        Path(command[-3]).write_text(json.dumps([]))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("RAGITUP_SECRET_KEY", "secret")
    monkeypatch.setenv("PGPASSWORD", "secret")
    assert read_layout(tmp_path / "file", 1, 1) == []
    assert "PATH" in seen
    assert "secret" not in seen.values()
