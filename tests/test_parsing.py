import io
import re
import tracemalloc
import zipfile
import zlib
from datetime import datetime, time
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import docx
import pytest
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE
from pptx.util import Inches
from pypdf import PdfWriter

from ragitup.knowledge import parsing, webpage
from ragitup.knowledge.parsing import UnreadableFile, read_blocks, read_text


def pdf_with_text(*pages: str) -> bytes:
    return pdf(*[f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET" for text in pages])


def pdf(*pages: str) -> bytes:
    """Return a PDF with a page for each drawing. F1 is a normal font and F2 a bold one."""
    numbers = range(5, 5 + 2 * len(pages), 2)
    kids = " ".join(f"{number} 0 R" for number in numbers).encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages)),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
    ]
    for number, page in zip(numbers, pages, strict=True):
        stream = page.encode()
        objects += [
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R"
            b" /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>" % (number + 1),
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        ]
    data = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(data)
    size = len(objects) + 1
    data += b"xref\n0 %d\n0000000000 65535 f \n" % size
    data += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return data + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (size, start)


def pdf_without_text(password: str | None = None) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    if password:
        writer.encrypt(password)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def scanned_pdf() -> bytes:
    buffer = io.BytesIO()
    Image.new("L", (100, 100), "white").save(buffer, "PDF")
    return buffer.getvalue()


def word_file() -> bytes:
    document = docx.Document()
    document.add_paragraph("Before the table.")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Lunch"
    table.cell(0, 1).text = "Noon"
    document.add_paragraph("After the table.")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def excel_file(sheets: dict[str, list[list[Any]]]) -> bytes:
    book = Workbook()
    book.remove(book.worksheets[0])
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def slides_file() -> bytes:
    """Return a title slide with notes, a slide with a table and a group, and a hidden one."""
    deck = Presentation()
    first, second, hidden = (deck.slides.add_slide(deck.slide_layouts[n]) for n in (1, 5, 5))
    first.shapes.title.text = "Travel\nrules"
    first.placeholders[1].text = "Book early\nAsk Ada\vfirst"
    first.notes_slide.notes_text_frame.text = "Mention the new form."
    second.shapes.title.text = "Limits"
    area = (Inches(1), Inches(2), Inches(5), Inches(2))
    table = second.shapes.add_table(3, 3, *area).table
    for row, texts in enumerate([("City", "Limits", ""), ("Bonn", "120", "30"), ("", "90", "20")]):
        for column, text in enumerate(texts):
            table.cell(row, column).text = text
    table.cell(0, 1).merge(table.cell(0, 2))
    table.cell(1, 0).merge(table.cell(2, 0))
    second.shapes.add_group_shape().shapes.add_textbox(*area).text_frame.text = "In a group"
    hidden.shapes.title.text = "Old prices"
    hidden._element.set("show", "0")
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def changed(archive: bytes, name: str, pattern: str, new: str) -> bytes:
    """Replace text in one entry of an archive, which must be there."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(archive)) as old, zipfile.ZipFile(buffer, "w") as copy:
        assert name in old.namelist()
        for entry in old.namelist():
            data = old.read(entry)
            if entry == name:
                text, count = re.subn(pattern, new, data.decode())
                assert count
                data = text.encode()
            copy.writestr(entry, data)
    return buffer.getvalue()


def read(tmp_path: Path, kind: str, content: bytes) -> str:
    path = tmp_path / "file"
    path.write_bytes(content)
    return read_text(read_blocks(path, kind))


def test_pdf(tmp_path: Path) -> None:
    assert "Refunds take 14 days" in read(tmp_path, "pdf", pdf_with_text("Refunds take 14 days"))


def test_thorough_reader_explains_a_pdf_without_pages(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(pdf())
    with pytest.raises(UnreadableFile, match="No text was found"):
        read_blocks(path, "pdf", thorough=True)


def test_time_to_wait_for_docling_depends_on_the_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = []

    def read_layout(path: Path, first: int, last: int) -> list[dict[str, Any]]:
        seen.append((first, last))
        return [{"text": f"Text {n}", "heading": False, "page": n} for n in range(first, last + 1)]

    monkeypatch.setattr(parsing, "read_layout", read_layout)
    path = tmp_path / "file"
    many_lines = "BT /F1 9 Tf 10 TL 72 720 Td " + "(line) Tj T* " * 50 + "ET"
    path.write_bytes(pdf(*[many_lines] * 5))
    read_blocks(path, "pdf", thorough=True)
    # Docling reads from the first to the last chosen page. The others are left out afterwards.
    blocks = read_blocks(path, "pdf", thorough=True, pages="2, 4")
    assert seen == [(1, 5), (2, 4)]
    assert [block.page for block in blocks] == [2, 4]
    monkeypatch.setattr(parsing, "MAX_BLOCKS", 100)
    with pytest.raises(UnreadableFile, match="too long"):
        read_blocks(path, "pdf", thorough=True)
    assert len(seen) == 2


@pytest.mark.parametrize(
    ("pages", "found"),
    [("", [1, 2, 3, 4]), ("2", [2]), ("1-2, 4", [1, 2, 4]), ("3–9", [3, 4]), ("2,1", [1, 2])],
)
def test_only_the_chosen_pages_are_read(tmp_path: Path, pages: str, found: list[int]) -> None:
    path = tmp_path / "file"
    path.write_bytes(pdf_with_text("One", "Two", "Three", "Four"))
    blocks = read_blocks(path, "pdf", pages=pages)
    assert [block.page for block in blocks if block.text.strip()] == found
    with pytest.raises(UnreadableFile, match="only 4 pages"):
        read_blocks(path, "pdf", pages="5-6")


def test_scans_are_only_read_if_wanted_and_there_are_any(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[list[int]] = []

    def read_scans(path: Path, pages: list[int]) -> list[dict[str, Any]]:
        asked.append(pages)
        return [{"text": "Scanned", "heading": False, "page": page} for page in pages]

    monkeypatch.setattr(parsing, "read_scans", read_scans)
    path = tmp_path / "file"
    writer = PdfWriter()
    for part in scanned_pdf(), pdf_with_text("Typed"), pdf(""), scanned_pdf():
        writer.append(io.BytesIO(part))
    writer.write(path)
    assert read_text(read_blocks(path, "pdf")).split() == ["Typed"]
    assert read_text(read_blocks(path, "pdf", pages="2-3", scans=True)).split() == ["Typed"]
    assert asked == []
    text = read_text(read_blocks(path, "pdf", scans=True))
    assert text.split() == ["Scanned", "Typed", "Scanned"]
    assert asked == [[1, 4]]


@pytest.mark.parametrize("pages", ["x", "0", "3-1", "1,,2", "1-", "-3", "1-10001"])
def test_pages_that_make_no_sense_are_refused(pages: str) -> None:
    with pytest.raises(ValueError):
        parsing.page_ranges(pages)


def test_word_keeps_text_and_tables_in_order(tmp_path: Path) -> None:
    assert read(tmp_path, "docx", word_file()) == "Before the table.\nLunch\tNoon\nAfter the table."


def test_merged_table_cells_appear_once(tmp_path: Path) -> None:
    document = docx.Document()
    table = document.add_table(rows=2, cols=3)
    table.cell(0, 0).merge(table.cell(0, 2)).text = "Opening hours"
    for column, text in enumerate(("Monday", "9:00", "17:00")):
        table.cell(1, column).text = text
    buffer = io.BytesIO()
    document.save(buffer)
    assert read(tmp_path, "docx", buffer.getvalue()) == "Opening hours\nMonday\t9:00\t17:00"


def test_cell_merged_over_rows_is_repeated_on_each_row(tmp_path: Path) -> None:
    document = docx.Document()
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).merge(table.cell(1, 0)).text = "When is lunch?"
    table.cell(0, 1).text = "Noon"
    table.cell(1, 1).text = "One on Fridays"
    buffer = io.BytesIO()
    document.save(buffer)
    text = read(tmp_path, "docx", buffer.getvalue())
    assert text == "When is lunch?\tNoon\nWhen is lunch?\tOne on Fridays"


def test_word_file_that_hides_its_real_size_uses_little_memory(tmp_path: Path) -> None:
    source = io.BytesIO(word_file())
    buffer = io.BytesIO()
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as new:
        for name in old.namelist():
            bomb = name == "docProps/thumbnail.jpeg"
            new.writestr(name, bytes(100 * 1024 * 1024) if bomb else old.read(name))
        # The list of contents says 10 bytes, with a checksum that matches those 10.
        entry = new.getinfo("docProps/thumbnail.jpeg")
        entry.file_size, entry.CRC = 10, zlib.crc32(bytes(10))
    tracemalloc.start()
    try:
        read(tmp_path, "docx", buffer.getvalue())
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 50 * 1024 * 1024


@pytest.mark.parametrize("limit", ["MAX_PAGES", "MAX_CHARACTERS"])
def test_file_with_too_much_content_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    monkeypatch.setattr(parsing, limit, 0)
    with pytest.raises(UnreadableFile, match="too long"):
        read(tmp_path, "pptx", slides_file())
    with pytest.raises(UnreadableFile, match="too long"):
        read(tmp_path, "pdf", pdf_with_text("Refunds take 14 days"))


def test_file_with_too_many_lines_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parsing, "MAX_BLOCKS", 3)
    assert read(tmp_path, "txt", b"a\nb\nc") == "a\nb\nc"
    with pytest.raises(UnreadableFile, match="too long"):
        read(tmp_path, "txt", b"a\nb\nc\nd")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_text_encodings(tmp_path: Path, encoding: str) -> None:
    assert read(tmp_path, "txt", "Café déjà vu".encode(encoding)) == "Café déjà vu"


@pytest.mark.parametrize(
    ("content", "text"),
    [
        ('City,Limit\n"Bonn, old town",140\n\n', "City\tLimit\nBonn, old town\t140"),
        ('"City, or town";Limit\r\nBonn;"1,5\r\neuros"', "City, or town\tLimit\nBonn\t1,5 euros"),
        ("Only one column\nBonn", "Only one column\nBonn"),
    ],
)
def test_csv_keeps_rows_together(tmp_path: Path, content: str, text: str) -> None:
    assert read(tmp_path, "csv", content.encode()) == text


def test_excel_values_look_like_in_excel(tmp_path: Path) -> None:
    book = Workbook()
    sheet = book.worksheets[0]
    sheet.append(["Day", "Start", "Share", "Price", "Id", "Open", "Note", "Sum"])
    values = [
        datetime(2026, 5, 1),
        time(9, 30),
        0.255,
        0.1 + 0.2,
        123456789012345,
        True,
        "a\nb",
        "=1+1",
    ]
    sheet.append(values)
    sheet["C2"].number_format = "0.0%"
    sheet["D2"].number_format = '0.0" % of all"'
    sheet.append([datetime(2026, 5, 1, 14, 30)])
    buffer = io.BytesIO()
    book.save(buffer)
    # Excel saves the result of a formula next to it.
    content = changed(buffer.getvalue(), "xl/worksheets/sheet1.xml", r"<v ?/>|<v></v>", "<v>2</v>")
    assert read(tmp_path, "xlsx", content).splitlines()[1:] == [
        "2026-05-01\t09:30:00\t25.5%\t0.3\t123456789012345\tTrue\ta b\t2",
        "2026-05-01 14:30:00",
    ]


def test_excel_title_empty_rows_and_empty_first_column(tmp_path: Path) -> None:
    rows: list[list[Any]] = [
        [None, "Limits 2026"],
        [],
        [None, "City", "Hotel"],
        [],
        [None, "Bonn", 120],
        ["x", "y", 5],
    ]
    content = excel_file({"Any": rows})
    # Some programs write a size that is too small.
    content = changed(content, "xl/worksheets/sheet1.xml", 'ref="[^"]+"', 'ref="A1"')
    path = tmp_path / "file"
    path.write_bytes(content)
    blocks = read_blocks(path, "xlsx")
    assert [block.text for block in blocks] == [
        "Limits 2026\n", "City\tHotel\n", "Bonn\t120\n", "x y\t5\n",
    ]  # fmt: skip
    assert [block.table for block in blocks] == [0, 1, 1, 1]
    assert blocks[2].cells == ((0, "Bonn"), (1, "120"))


def test_excel_sheets_are_named_and_hidden_ones_left_out(tmp_path: Path) -> None:
    content = excel_file({"May": [["Bonn", 1]], "Empty": [], "Cities": [["Oslo"]], "Pay": [["x"]]})
    hidden = changed(
        content,
        "xl/workbook.xml",
        'name="Pay"([^/]*)state="visible"',
        r'name="Pay"\1state="hidden"',
    )
    assert read(tmp_path, "xlsx", hidden) == "May\nBonn\t1\nCities\nOslo"


def test_hidden_excel_columns_are_left_out_but_filtered_rows_are_not(tmp_path: Path) -> None:
    book = Workbook()
    sheet = book.worksheets[0]
    for row in (["Name", "Pay", "Team"], ["Ada", 9000, "Tools"], ["Bob", 8000, "Sales"]):
        sheet.append(row)
    sheet.column_dimensions["B"].hidden = True
    sheet.row_dimensions[3].hidden = True
    buffer = io.BytesIO()
    book.save(buffer)
    text = read(tmp_path, "xlsx", buffer.getvalue())
    assert text == "Name\tTeam\nAda\tTools\nBob\tSales"


def test_damaged_excel_columns_and_repeated_sheets_take_no_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = excel_file({"May": [["Bonn", 1]], "June": [["Oslo", 2]]})
    twice = changed(content, "xl/_rels/workbook.xml.rels", "sheet2.xml", "sheet1.xml")
    assert read(tmp_path, "xlsx", twice).count("Bonn") == 1
    column = '<col min="-999999999999" max="1" hidden="1"/>'
    sheet = "xl/worksheets/sheet1.xml"
    hidden = changed(content, sheet, "<sheetData>", f"<cols>{column}</cols><sheetData>")
    with pytest.raises(UnreadableFile, match="damaged"):
        read(tmp_path, "xlsx", hidden)
    monkeypatch.setattr(parsing, "MAX_COLUMNS", 2)
    many = changed(content, sheet, "<sheetData>", f"<cols>{column * 3}</cols><sheetData>")
    with pytest.raises(UnreadableFile, match="damaged"):
        read(tmp_path, "xlsx", many)


def test_excel_file_with_xml_entities_is_refused(tmp_path: Path) -> None:
    """openpyxl only does this while defusedxml is installed, which Docling brings along."""
    entity = '<!DOCTYPE x [<!ENTITY a "Bonn">]>'
    content = changed(
        excel_file({"Any": [["Oslo", "x"]]}),
        "xl/worksheets/sheet1.xml",
        r"^(<\?xml.*?\?>)?",
        rf"\1{entity}",
    )
    with pytest.raises(UnreadableFile, match="damaged"):
        read(tmp_path, "xlsx", content)


def test_empty_excel_cells_count_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    content = excel_file({"May": [["Bonn"]], "June": [["Oslo"]]})
    content = changed(content, "xl/worksheets/sheet2.xml", 'r="A1"', 'r="CV1"')
    monkeypatch.setattr(parsing, "MAX_CELLS", 103)
    assert read(tmp_path, "xlsx", content) == "May\nBonn\nJune\nOslo"
    monkeypatch.setattr(parsing, "MAX_CELLS", 102)
    with pytest.raises(UnreadableFile, match="too long"):
        read(tmp_path, "xlsx", content)


def test_excel_rows_far_below_the_last_possible_one_are_not_waited_for(tmp_path: Path) -> None:
    content = excel_file({"Any": [["Bonn", 1], ["Oslo", 2]]})
    content = changed(content, "xl/worksheets/sheet1.xml", 'r="2"', 'r="999999999999"')
    assert read(tmp_path, "xlsx", content) == "Bonn\t1"


@pytest.mark.parametrize("columns", [1, 2])
def test_excel_text_shared_by_many_cells_is_limited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, columns: int
) -> None:
    monkeypatch.setattr(parsing, "MAX_CHARACTERS", 5_000)
    with pytest.raises(UnreadableFile, match="too long"):
        read(tmp_path, "xlsx", excel_file({"Any": [["x" * 1000] * columns] * 10}))


def test_slides(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(slides_file())
    blocks = read_blocks(path, "pptx")
    assert [(block.page, block.text) for block in blocks] == [
        (1, "Travel rules\n"), (1, "Book early\n"), (1, "Ask Ada\n"), (1, "first\n"),
        (1, "Mention the new form.\n"),
        (2, "Limits\n"), (2, "City\tLimits\n"), (2, "Bonn\t120\t30\n"), (2, "Bonn\t90\t20\n"),
        (2, "In a group\n"),
    ]  # fmt: skip
    assert [block.text for block in blocks if block.heading] == ["Travel rules\n", "Limits\n"]
    assert blocks[6].cells == ((0, "City"), (1, "Limits"))


def test_repeated_parts_of_slides_are_left_out(tmp_path: Path) -> None:
    content = changed(
        slides_file(), "ppt/slides/slide1.xml", '<p:ph idx="1"/>', '<p:ph type="ftr" idx="11"/>'
    )
    assert "Book early" in read(tmp_path, "pptx", slides_file())
    assert "Book early" not in read(tmp_path, "pptx", content)


def test_notes_shared_by_slides_are_read_once(tmp_path: Path) -> None:
    deck = Presentation(io.BytesIO(slides_file()))
    first, second = deck.slides[0], deck.slides[1]
    second.part.relate_to(first.notes_slide.part, RELATIONSHIP_TYPE.NOTES_SLIDE)
    buffer = io.BytesIO()
    deck.save(buffer)
    assert read(tmp_path, "pptx", buffer.getvalue()).count("Mention the new form.") == 1


def test_slide_listed_twice_is_read_once(tmp_path: Path) -> None:
    content = changed(
        slides_file(), "ppt/presentation.xml", r'<p:sldId id="256" (r:id="\w+")/>',
        r'<p:sldId id="256" \1/><p:sldId id="999" \1/>',
    )  # fmt: skip
    assert read(tmp_path, "pptx", content).count("Travel rules") == 1


WEB_PAGE = """<!doctype html><title>Travel | Example</title><nav>Menu</nav><h1>Travel</h1>
<p>Book <b>early</b>.</p><h2>Limits</h2>
<table><caption>In euros</caption>
<tr><th rowspan="2">City<th colspan="2">Limits<th>Note
<tr><td>Hotel</td><td><p>Food</p></td><td></td></tr>
<tr><td>Bonn</td><td>120</td><td>30</td><td>by<br>train</td></tr></table>
<table><tr><td><table><tr><td>Only</td></tr></table><p>arranged</p></td><td>here</td></tr></table>
"""


def test_web_page_keeps_headings_and_tables(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_text(WEB_PAGE, encoding="utf-8")
    blocks = read_blocks(path, "html")
    assert [(block.text, block.level, block.table) for block in blocks] == [
        ("Travel | Example\n", 0, 0), ("Travel\n", 1, 0), ("Book early.\n", 0, 0),
        ("Limits\n", 2, 0), ("In euros\n", 0, 0),
        ("City\tLimits\tNote\n", 0, 1), ("City\tHotel\tFood\t\n", 0, 1),
        ("Bonn\t120\t30\tby train\n", 0, 1),
        ("Only\n", 0, 0), ("arranged\n", 0, 0), ("here\n", 0, 0),
    ]  # fmt: skip
    assert blocks[5].cells == ((0, "City"), (1, "Limits"), (3, "Note"))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_web_page_encodings(tmp_path: Path, encoding: str) -> None:
    page = f'<meta charset="{encoding}"><title>Café</title><p>déjà vu'
    assert read(tmp_path, "html", page.encode(encoding)) == "Café\ndéjà vu"


def test_web_page_with_too_many_cells_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(webpage, "MAX_PIECES", 1_000)
    cells = "<table><tr>" + "<td rowspan=999>" * 100 + "<tr><td>" * 20
    with pytest.raises(UnreadableFile, match="too long"):
        read(tmp_path, "html", cells.encode())
    with pytest.raises(UnreadableFile, match="too long"):
        read(tmp_path, "html", b"<p>x" * 1_000)


def email(html: str = "") -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = "Hotel in Köln"
    message["From"] = "Ada <ada@example.com>"
    message["To"] = "team@example.com"
    message["Date"] = "Fri, 01 May 2026 09:30:00 +0200"
    if html:
        message.set_content(html, subtype="html")
    else:
        message.set_content("Hello,\n\nthe limit is 120 €.\n")
    return message


HEADERS = """Hotel in Köln
From: Ada <ada@example.com>
To: team@example.com
Date: Fri, 01 May 2026 09:30:00 +0200
"""


def test_email_with_attachment(tmp_path: Path) -> None:
    message = email()
    message.add_alternative("<p>Not this one</p>", subtype="html")
    message.add_attachment(b"secret", maintype="application", subtype="pdf", filename="Plan.pdf")
    text = HEADERS + "Attachments: Plan.pdf\nHello,\n\nthe limit is 120 €."
    assert read(tmp_path, "eml", message.as_bytes()) == text
    # Mail programs save the lines with the ends that Windows uses.
    windows = message.as_bytes().replace(b"\n", b"\r\n")
    assert read(tmp_path, "eml", windows) == text


def test_unusual_emails(tmp_path: Path) -> None:
    raw = (
        "Subject: =?iso-8859-1?q?K=F6ln?= =?utf-8?b?w7xiZXI=?=\n"
        "From: Zoë <zoe@example.com>\nContent-Type: text/plain; charset=nope\n\nGrüße"
    )
    assert read(tmp_path, "eml", raw.encode()) == "Kölnüber\nFrom: Zoë <zoe@example.com>\nGrüße"
    # The standard library needs hours for a header like this.
    long = (
        b"Subject: Hi\nTo: " + b'"' * 1_000_000 + b"\nContent-Type: text/plain;" + b"a=b;" * 99_999
    )
    assert len(read(tmp_path, "eml", long + b"\n\nText")) == len("Hi\nTo: \nText") + 10_000


def test_email_that_is_a_web_page(tmp_path: Path) -> None:
    message = email(
        "<title>Mail</title><table><tr><td><h1>Limits</h1><p>120 €</p></td></tr></table>"
    )
    assert read(tmp_path, "eml", message.as_bytes()) == HEADERS + "Limits\n120 €"


def zip_without_a_document() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("other.txt", "text")
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("kind", "content", "message"),
    [
        ("pdf", b"", "empty"),
        ("txt", b"  \n ", "No text was found"),
        ("pdf", b"not a pdf", "PDF is damaged"),
        ("pdf", pdf_with_text("Cut off")[:200], "PDF is damaged"),
        ("pdf", pdf_without_text(), "turn on “Read scanned pages”"),
        ("pdf", pdf_without_text("secret"), "protected with a password"),
        ("docx", b"not a word file", "Word file is damaged"),
        ("docx", zip_without_a_document(), "Word file is damaged"),
        ("docx", bytes.fromhex("d0cf11e0a1b11ae1") + b"x", "Word file is protected"),
        ("xlsx", b"not an excel file", "Excel file is damaged"),
        ("xlsx", zip_without_a_document(), "Excel file is damaged"),
        ("xlsx", bytes.fromhex("d0cf11e0a1b11ae1") + b"x", "Excel file is protected"),
        ("html", b"<script>x</script>", "No text was found"),
        ("eml", b"Only some text", "not a saved email"),
        ("pptx", b"not a slide show", "PowerPoint file is damaged"),
        ("pptx", word_file(), "PowerPoint file is damaged"),
        ("xlsx", excel_file({"Any": []}), "No text was found"),
        ("xlsx", excel_file({"Any": [["x"] * 16_385]}), "more than 16,384 columns"),
        ("txt", b"\x00\x01\x02", "not a plain text file"),
        ("csv", b'"' + b"x" * 200_000, "CSV file is damaged"),
        ("csv", b"City\nBonn" + b"," * 16_384, "more than 16,384 columns"),
    ],
)
def test_unusable_files_are_explained(
    tmp_path: Path, kind: str, content: bytes, message: str
) -> None:
    with pytest.raises(UnreadableFile, match=message):
        read(tmp_path, kind, content)
