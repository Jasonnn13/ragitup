"""Removes text that belongs to the pages of a document, not to its content."""

import re
from collections import defaultdict
from itertools import groupby

from ragitup.knowledge.parsing import Block

# Lines at the top and at the bottom of a page that can be a header or a footer.
EDGE = 3
# Longer lines are neither a header nor an entry in a table of contents.
MAX_LINE = 200

# Whether it is at the top, the text, and how far its number is from the page number.
_Key = tuple[bool, str, int | None]

_TITLE = re.compile(r"(?:table of )?contents:?", re.IGNORECASE)
_DOTS = re.compile(r"\.{4,}|(?:\. ){4,}|…{2,}")
_LAST_NUMBER = re.compile(r"\s(\d{1,4})$|[.…](\d{1,4})$")


def without_page_edges(blocks: list[Block]) -> list[Block]:
    """Remove headers, footers and page numbers that repeat on pages close to each other.

    The first copy of a repeated line stays, so no text is lost. Page numbers all go.
    """
    edges: list[list[tuple[int, list[_Key]]]] = []
    pages_with: dict[_Key, list[int]] = defaultdict(list)
    for page, group in groupby(enumerate(blocks), key=lambda item: item[1].page):
        lines = [(n, " ".join(block.text.split())) for n, block in group if block.text.strip()]
        for top, outer in ((True, lines[:EDGE]), (False, lines[::-1][:EDGE])):
            side = [(n, _keys(text, page, top)) for n, text in outer]
            edges.append(side)
            for key in {key for _, keys in side for key in keys}:
                pages_with[key].append(page)
    repeated = {key for key, pages in pages_with.items() if _close(pages)}
    removed = set()
    seen = set()
    for side in edges:
        # From the edge of the page inward, up to the first line that belongs to the text.
        for n, (same, *counted) in side:
            if repeated.intersection(counted):
                removed.add(n)
            elif same in repeated:
                if same in seen:
                    removed.add(n)
                seen.add(same)
            else:
                break
    return _rest(blocks, removed)


def _keys(text: str, page: int, top: bool) -> list[_Key]:
    """Return what the line has in common with the same line on other pages.

    The first is its text. The others leave out a number that grows with the page number.
    """
    if len(text) > MAX_LINE:
        return [(top, f"{page}", None)]
    numbers = list(re.finditer(r"[0-9]{1,5}", text))
    counted: list[_Key] = [
        (top, f"{text[: found.start()]}\0{text[found.end() :]}", int(found[0]) - page)
        for found in numbers[:3] + numbers[3:][-3:]  # Each needs a copy of the line.
    ]
    return [(top, text, None), *counted]


def _close(pages: list[int]) -> bool:
    """Tell whether three of the pages are close. Left and right pages can have other headers."""
    return any(third - first <= 4 for first, third in zip(pages, pages[2:], strict=False))


def without_contents(blocks: list[Block]) -> list[Block]:
    """Remove tables of contents: lines that end with page numbers which never go down."""
    removed: set[int] = set()
    n = 0
    while n < len(blocks):
        if not blocks[n].text.strip():  # Else a run of empty lines is read again for each one.
            n += 1
            continue
        titled = _TITLE.fullmatch(blocks[n].text.strip()) is not None
        entries, end = _entries(blocks, n + titled, titled)
        # Without a title, a short list with dots can be something else, such as prices.
        if entries >= (3 if titled else 5):
            removed.update(range(n, end))
        n = max(end, n + 1)
    return _rest(blocks, removed)


def _entries(blocks: list[Block], start: int, titled: bool) -> tuple[int, int]:
    """Return how many entries of a table of contents follow, and where they end."""
    entries = last = 0
    end = start
    wrapped = False
    for n in range(start, len(blocks)):
        text = blocks[n].text.strip()
        if blocks[n].contents:  # The reader recognized it.
            entries, end = entries + 5, n + 1
            continue
        if not text:
            continue
        page = None if blocks[n].table or len(text) > MAX_LINE else _LAST_NUMBER.search(text)
        if page and (titled or _DOTS.search(text)):
            number = int(page[1] or page[2])
            if number < last:
                break
            entries, last, end, wrapped = entries + 1, number, n + 1, False
        elif wrapped or not (entries or titled):
            break
        else:
            wrapped = True  # A long entry can continue on the next line.
    return entries, end


def _rest(blocks: list[Block], removed: set[int]) -> list[Block]:
    rest = [block for n, block in enumerate(blocks) if n not in removed]
    return rest if any(block.text.strip() for block in rest) else blocks
