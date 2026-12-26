"""Reads the text out of uploaded files."""

import zipfile
from pathlib import Path

import docx
from docx.table import Table
from pypdf import PdfReader

KINDS = {".pdf": "pdf", ".docx": "docx", ".txt": "txt"}
MAX_UNPACKED_BYTES = 300 * 1024 * 1024


class UnreadableFile(Exception):
    """The file cannot be used. The message is shown to the person who uploaded it."""


def read_text(path: Path, kind: str) -> str:
    if path.stat().st_size == 0:
        raise UnreadableFile("This file is empty.")
    text = {"pdf": _read_pdf, "docx": _read_docx, "txt": _read_txt}[kind](path)
    if not text.strip():
        raise UnreadableFile(
            "No text was found. If this is a scan or a photo, convert it to a file with"
            " selectable text first."
        )
    return text


def _read_pdf(path: Path) -> str:
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise UnreadableFile("This PDF is protected with a password. Remove it and try again.")
        return "\n".join(page.extract_text() for page in reader.pages)
    except UnreadableFile:
        raise
    except Exception as error:  # pypdf raises many different types for damaged files
        raise UnreadableFile("This PDF is damaged and cannot be read.") from error


def _read_docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            unpacked = sum(entry.file_size for entry in archive.infolist())
        if unpacked > MAX_UNPACKED_BYTES:
            raise UnreadableFile("This Word file is too large once unpacked.")
        lines = []
        for block in docx.Document(str(path)).iter_inner_content():
            if isinstance(block, Table):
                lines += ["\t".join(cell.text for cell in row.cells) for row in block.rows]
            else:
                lines.append(block.text)
        return "\n".join(lines)
    except UnreadableFile:
        raise
    except Exception as error:  # python-docx raises many different types for damaged files
        raise UnreadableFile("This Word file is damaged and cannot be read.") from error


def _read_txt(path: Path) -> str:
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
