"""Splits text into chunks, the passages that search finds."""

import re
from bisect import bisect_right
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import groupby

from ragitup.knowledge.parsing import Block, read_text, within_limit

# shortcut: estimates tokens from length, which fits English; use a tokenizer for other languages
CHARACTERS_PER_TOKEN = 4
# Column names are repeated in each passage of a table.
MAX_NAME = 120

_QUESTION = re.compile(r"\s*(?:q|question)\s*:\s*(.*)", re.IGNORECASE)
_ANSWER = re.compile(r"\s*(?:a|answer)\s*:\s*(.*)", re.IGNORECASE)


@dataclass(frozen=True)
class Rules:
    """How text is split, whatever the way that was chosen."""

    # In tokens.
    size: int
    # The percentage of a chunk that is repeated in the next one.
    overlap: int
    delimiters: list[str]
    # Give a table chunks of its own, with this many tokens of the text before and after it.
    tables_apart: bool = False
    table_context: int = 0


def read_delimiters(text: str) -> list[str]:
    return [end.replace("\\n", "\n") for end in text.split()]


def split_small(text: str, size: int, delimiters: str) -> list[str]:
    """Return the small parts of a passage that are searched next to it. None if it is short."""
    if not size or len(text) <= size * CHARACTERS_PER_TOKEN:
        return []
    return split_general(text, size, 0, read_delimiters(delimiters))


def split_text(blocks: list[Block], rules: Rules) -> list[str]:
    text = read_text(blocks)
    limit = rules.size * CHARACTERS_PER_TOKEN
    has_table = any(block.table for block in blocks)
    # A table that fits into one chunk with its text needs nothing else.
    if not rules.tables_apart or not has_table or len(text.strip()) <= limit:
        return split_general(text, rules.size, rules.overlap, rules.delimiters)
    return within_limit(_split_with_tables(blocks, rules))


def _split_with_tables(blocks: list[Block], rules: Rules) -> Iterator[str]:
    parts: list[str] = []
    # Each with its place in the text, and where the text before it ends without white space.
    tables: deque[tuple[int, int, list[Block]]] = deque()
    length = end = 0
    for table, group in groupby(blocks, key=lambda block: block.table):
        if table:
            tables.append((length, end, list(group)))
            continue
        part = "".join(block.text for block in group)
        if part.strip():
            end = length + len(part.rstrip())
        length += len(part)
        parts.append(part)
    text = "".join(parts)
    limit = rules.size * CHARACTERS_PER_TOKEN
    # So the table itself always gets at least half of the chunk.
    context = min(rules.table_context * CHARACTERS_PER_TOKEN, limit // 4)

    def tables_until(done: int) -> Iterator[str]:
        """Split the tables that are above this place in the text."""
        while tables and tables[0][1] <= done:
            place, _, rows = tables.popleft()
            before = _last_words(text[max(place - context - 1, 0) : place], context).strip()
            after = _first_words(text[place : place + context + 1], context).strip()
            room = limit - len(before) - len(after) - 2
            for part in _split_table(rows, room, rules.delimiters):
                yield "\n".join(filter(None, (before, part, after)))

    yield from tables_until(0)
    start = -1
    for chunk in split_general(text, rules.size, rules.overlap, rules.delimiters):
        start = text.find(chunk, start + 1)
        yield chunk
        yield from tables_until(start + len(chunk))
    # Text that repeats itself can be found too early, so some tables can be left.
    yield from tables_until(len(text))


def _split_table(rows: list[Block], room: int, delimiters: list[str]) -> Iterator[str]:
    """Return parts of a table that each start with its column names."""
    names = ""
    if len(rows) > 1:
        names = rows[0].text.strip()[: room // 2] + "\n"
        rows = rows[1:]
    current = ""
    for row in rows:
        if current and len(names) + len(current) + len(row.text) > room:
            yield (names + current).strip()
            current = ""
        if len(names) + len(row.text) > room:
            size = (room - len(names)) // CHARACTERS_PER_TOKEN
            yield from (names + part for part in split_general(row.text, size, 0, delimiters))
        else:
            current += row.text
    if current:
        yield (names + current).strip()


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


def _first_words(text: str, room: int) -> str:
    return text if len(text) <= room else text[: room + 1].rpartition(" ")[0]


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


def split_rows(blocks: list[Block], rules: Rules) -> list[str] | None:
    """Return one chunk for each table row, with its column names. None if there is no table.

    Text around the tables is split like any other. The name of a sheet is on each of its rows.
    """
    if not any(block.table for block in blocks):
        return None
    blocks = [block for block in blocks if not (block.sheet and block.heading)]

    def split() -> Iterator[str]:
        for table, group in groupby(blocks, key=lambda block: block.table):
            if not table:
                yield from split_text(list(group), rules)
                continue
            first, *rows = group
            starts = [column for column, _ in first.cells]
            names = [text[:MAX_NAME] for _, text in first.cells]
            for row in rows:
                sheet = [f"Sheet: {row.sheet}"] if row.sheet else []
                yield "\n".join(within_limit([*sheet, *_named(row, starts, names)]))
            if not rows:  # A table with only one row has no column names.
                yield first.text.strip()

    return [chunk for chunk in within_limit(split()) if chunk]


def _named(row: Block, starts: list[int], names: list[str]) -> Iterator[str]:
    """Return "name: value" for each cell."""
    for column, value in row.cells:
        if value:
            # The name of a merged cell covers the columns after it.
            position = bisect_right(starts, column)
            name = names[position - 1] if position else ""
            yield f"{name}: {value}" if name else value


def split_pages(blocks: list[Block]) -> list[str]:
    pages = groupby(blocks, key=lambda block: block.page)
    texts = ["".join(block.text for block in page).strip() for _, page in pages]
    return [text for text in texts if text]
