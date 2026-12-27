"""Splits text into chunks, the passages that search finds."""

import re
from itertools import groupby

from ragitup.knowledge.parsing import Block

# shortcut: estimates tokens from length, which fits English; use a tokenizer for other languages
CHARACTERS_PER_TOKEN = 4

_QUESTION = re.compile(r"\s*(?:q|question)\s*:\s*(.*)", re.IGNORECASE)
_ANSWER = re.compile(r"\s*(?:a|answer)\s*:\s*(.*)", re.IGNORECASE)


def split_general(text: str, size: int, overlap: int, delimiters: list[str]) -> list[str]:
    """Join neighboring sentences until a chunk is full.

    size is in tokens. overlap is the percentage of a chunk repeated in the next one.
    """
    limit = size * CHARACTERS_PER_TOKEN
    chunks: list[str] = []
    current = ""
    for piece in _pieces(text, limit, delimiters):
        if current and len(current) + len(piece) > limit:
            chunks.append(current)
            room = min(limit * overlap // 100, limit - len(piece))
            current = _last_words(current, room)
        current += piece
    chunks.append(current)
    return [chunk.strip() for chunk in chunks if chunk.strip()]


def _pieces(text: str, limit: int, delimiters: list[str]) -> list[str]:
    # Punctuation splits only at the end of a word, so "3.5" stays in one piece.
    ends = "|".join(re.escape(d) if d.isspace() else re.escape(d) + r"(?=\s|$)" for d in delimiters)
    parts = [*re.split(f"((?:{ends})+)", text), ""]
    pieces = []
    for words, end in zip(parts[::2], parts[1::2], strict=True):
        piece = words + end
        while len(piece) > limit:
            cut = piece.rfind(" ", 1, limit) + 1 or limit
            pieces.append(piece[:cut])
            piece = piece[cut:]
        pieces.append(piece)
    return pieces


def _last_words(text: str, room: int) -> str:
    if room <= 0:
        return ""
    if len(text) <= room:
        return text
    tail = text[-room:]
    start = re.search(r"\s", tail)
    return tail[start.end() :] if start else ""


def split_questions(text: str) -> list[str]:
    """Return one chunk for each question with its answer.

    Understands "Q: ... A: ..." and lines or table rows with a question, a tab and an answer.
    """
    pairs: list[tuple[list[str], list[str]]] = []
    target: list[str] | None = None
    for line in text.splitlines():
        if question := _QUESTION.fullmatch(line):
            pairs.append(([question[1]], []))
            target = pairs[-1][0]
        elif pairs and (answer := _ANSWER.fullmatch(line)):
            target = pairs[-1][1]
            target.append(answer[1])
        elif line.count("\t") == 1 and all(part.strip() for part in line.split("\t")):
            first, second = line.split("\t")
            pairs.append(([first], [second]))
            target = None
        elif target is not None:
            target.append(line)
    joined = [("\n".join(q).strip(), "\n".join(a).strip()) for q, a in pairs]
    return [f"Question: {q}\nAnswer: {a}" for q, a in joined if q and a]


def split_rows(
    blocks: list[Block], size: int, overlap: int, delimiters: list[str]
) -> list[str] | None:
    """Return one chunk for each table row, with its column names. None if there is no table.

    Text around the tables is split like any other.
    """
    if not any(block.table for block in blocks):
        return None
    chunks: list[str] = []
    for table, group in groupby(blocks, key=lambda block: block.table):
        rows = list(group)
        if table:
            # A table with only one row has no column names.
            chunks += [_named(row, rows[0]) for row in rows[1:]] or [rows[0].text.strip()]
        else:
            text = "".join(block.text for block in rows)
            chunks += split_general(text, size, overlap, delimiters)
    return [chunk for chunk in chunks if chunk]


def _named(row: Block, names: Block) -> str:
    """Write a row as one "name: value" for each line."""
    lines = []
    for column, value in row.cells:
        # The name of a merged cell covers the columns after it.
        name = next((text for start, text in reversed(names.cells) if start <= column), "")
        if value:
            lines.append(f"{name}: {value}" if name else value)
    return "\n".join(lines)


def split_pages(blocks: list[Block]) -> list[str]:
    pages = groupby(blocks, key=lambda block: block.page)
    texts = ["".join(block.text for block in page).strip() for _, page in pages]
    return [text for text in texts if text]
