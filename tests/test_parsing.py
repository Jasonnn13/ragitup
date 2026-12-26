import io
import zipfile
from pathlib import Path

import docx
import pytest
from pypdf import PdfWriter

from ragitup.knowledge.parsing import UnreadableFile, read_text


def pdf_with_text(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    data = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(data)
    data += b"xref\n0 6\n0000000000 65535 f \n"
    data += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return data + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % start


def pdf_without_text(password: str | None = None) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    if password:
        writer.encrypt(password)
    buffer = io.BytesIO()
    writer.write(buffer)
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


def read(tmp_path: Path, kind: str, content: bytes) -> str:
    path = tmp_path / "file"
    path.write_bytes(content)
    return read_text(path, kind)


def test_pdf(tmp_path: Path) -> None:
    assert "Refunds take 14 days" in read(tmp_path, "pdf", pdf_with_text("Refunds take 14 days"))


def test_word_keeps_text_and_tables_in_order(tmp_path: Path) -> None:
    assert read(tmp_path, "docx", word_file()) == "Before the table.\nLunch\tNoon\nAfter the table."


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_text_encodings(tmp_path: Path, encoding: str) -> None:
    assert read(tmp_path, "txt", "Café déjà vu".encode(encoding)) == "Café déjà vu"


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
        ("pdf", pdf_without_text(), "scan or a photo"),
        ("pdf", pdf_without_text("secret"), "protected with a password"),
        ("docx", b"not a word file", "Word file is damaged"),
        ("docx", zip_without_a_document(), "Word file is damaged"),
        ("txt", b"\x00\x01\x02", "not a plain text file"),
    ],
)
def test_unusable_files_are_explained(
    tmp_path: Path, kind: str, content: bytes, message: str
) -> None:
    with pytest.raises(UnreadableFile, match=message):
        read(tmp_path, kind, content)
