"""Splits a document at its headings, and puts the headings above each passage."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from ragitup.knowledge.chunking import CHARACTERS_PER_TOKEN, Rules, split_text
from ragitup.knowledge.parsing import Block, read_text, within_limit

MAX_HEADING = 120
# A longer line of plain text is not taken for a heading.
MAX_LINE = 100
# So a long list of headings leaves room for text.
MIN_TOKENS = 50

_ORDINAL = r"(?:\d{1,4}[a-z]?|[ivxlc]+|one|two|three|four|five|six|seven|eight|nine|ten)\b"
# A number and a word with a capital letter, but not a row of figures.
_NUMBER = re.compile(r"(\d{1,3}(?:\.\d{1,3}){0,4})([.)]?)\s+[^\W\d_a-z]")
_CONTENTS = re.compile(r"\.{4,}|(?:\. ){4,}|…{2,}")

# How each kind of document names its headings, with their level. 1 is the highest.
_WORDS = {
    "manual": [
        (rf"(?:part|chapter|section|appendix)\s+{_ORDINAL}", 1),
    ],
    "paper": [
        (
            r"(?:abstract|summary|keywords|introduction|background|related work|methods?"
            r"|methodology|materials and methods|results|results and discussion|discussion"
            r"|limitations|future work|conclusions?|references|bibliography|acknowledge?ments?"
            r"|appendix(?: [a-z])?)$",
            1,
        ),
    ],
    "book": [
        (rf"(?:part|book)\s+{_ORDINAL}", 1),
        (rf"(?:chapter|appendix)\s+{_ORDINAL}", 2),
        (r"(?:foreword|preface|prologue|introduction|epilogue|afterword|appendix)$", 2),
    ],
    "laws": [
        (rf"(?:part|title|book|schedule|annex|appendix)\s+{_ORDINAL}", 1),
        (rf"chapter\s+{_ORDINAL}", 2),
        (r"(?:article|section|art\.|sec\.|§§?)\s*\d{1,4}[a-z]?\b", 3),
    ],
}
# Numbered headings come below the named ones.
_NUMBERED_BELOW = {"manual": 1, "paper": 0, "book": 2, "laws": 3}
KINDS = tuple(_WORDS)


@dataclass(slots=True)
class _Section:
    path: tuple[str, ...]
    blocks: list[Block] = field(default_factory=list)

    @property
    def text(self) -> str:
        return read_text(self.blocks).strip()


def split_by_heading(
    blocks: list[Block],
    kind: str,
    deepest: int,
    combine: bool,
    rules: Rules,
) -> list[str] | None:
    """Return the passages, or None if the document has no headings.

    Headings below the deepest level do not start a passage. 0 means that all of them do.
    Combine joins small neighboring sections until a passage is full.
    """
    sections = _sections(blocks, kind, deepest)
    if not any(section.path for section in sections):
        return None
    limit = rules.size * CHARACTERS_PER_TOKEN

    def split() -> Iterator[str]:
        for group in _groups(sections, limit if combine else 0):
            above = group[0].path if len(group) == 1 else _shared([item.path for item in group])
            head = " > ".join(above)
            body = group[0].text if len(group) == 1 else "\n\n".join(_part(s, above) for s in group)
            parts = [body]
            if body and len(head) + len(body) > limit:
                # Only a section that was not joined with others can be too long.
                room = max(rules.size - len(head) // CHARACTERS_PER_TOKEN - 1, MIN_TOKENS)
                parts = split_text(group[0].blocks, replace(rules, size=room))
            yield from (f"{head}\n{part}".strip() for part in parts)

    return within_limit(split())


def _sections(blocks: list[Block], kind: str, deepest: int) -> list[_Section]:
    marked = any(block.heading for block in blocks)
    # Without a second level, "1. Press the button" is more likely a step than a heading.
    has_levels = any(re.match(r"\d{1,3}\.\d{1,3}[.)]?\s", block.text) for block in blocks)
    above: list[tuple[int, str]] = []
    sections = [_Section(())]
    known = 0  # The level of the last heading that has a number or a name like "Chapter 3".
    for block in blocks:
        text = " ".join(block.text.split())
        level, label = 0, text
        if block.level:
            level, label = block.level, text.lstrip("# ")
        elif block.heading:
            # One without a number is most likely a part of the last one that has it.
            level = _known_level(text, kind) or known + 1
        elif not block.table and (kind == "laws" or not marked):
            level, label = _written_heading(text, kind, has_levels)
        # Papers name only the usual sections, so others can follow on the same level.
        if level and (label[0].isdigit() or (kind != "paper" and _known_level(label, kind))):
            known = level
        while level and above and above[-1][0] >= level:
            above.pop()
        if level and (not deepest or len(above) < deepest):
            above.append((level, label[:MAX_HEADING]))
            sections.append(_Section(tuple(name for _, name in above)))
            if len(label) > MAX_HEADING or not text.endswith(label):
                sections[-1].blocks.append(block)
        else:
            sections[-1].blocks.append(block)
    # A heading directly above a lower one is already part of that one's path.
    return [
        section
        for section, following in zip(sections, [*sections[1:], _Section(())], strict=True)
        if section.text or (section.path and following.path[:-1] != section.path)
    ]


def _known_level(text: str, kind: str) -> int:
    """Return the level that the words or the number of a heading say, or 0."""
    for pattern, level in _WORDS[kind]:
        if re.match(pattern, text, re.IGNORECASE):
            return level
    if number := re.match(r"\d{1,3}(?:\.\d{1,3})*(?=[.)]?\s)", text):
        return _NUMBERED_BELOW[kind] + number[0].count(".") + 1
    return 0


def _written_heading(text: str, kind: str, has_levels: bool) -> tuple[int, str]:
    """Return the level and the heading if a line of plain text looks like one, or 0."""
    if not text or _CONTENTS.search(text):
        return 0, ""
    is_short = len(text) <= MAX_LINE and text[-1] not in ".,;:!?"
    if text[0].isupper() or text[0] == "§":
        for pattern, level in _WORDS[kind]:
            if not (found := re.match(pattern, text, re.IGNORECASE)):
                continue
            rest = text[found.end() :].lstrip()
            if is_short and (not rest or not rest[0].islower()):
                return level, text
            # "Article 5. The seller ..." is a heading and text in one line.
            # So is a paragraph like "Article 5 The seller ...". A shorter text can be one line
            # of a sentence that only mentions the article.
            if not rest or rest[0] in ".:–—-" or (rest[0].isupper() and len(text) > MAX_LINE):
                return level, found[0]
    if is_short and (number := _NUMBER.match(text)):
        depth = number[1].count(".") + 1
        if depth > 1 or has_levels or (kind == "laws" and number[2]):
            return _NUMBERED_BELOW[kind] + depth, text
    return 0, ""


def _groups(sections: list[_Section], limit: int) -> list[list[_Section]]:
    """Join neighbors that fit into the limit, but not across the heading above the first."""
    groups: list[list[_Section]] = []
    length = 0
    for section in sections:
        own = len(section.text) + sum(map(len, section.path)) + 2
        if groups:
            parent = max(len(groups[-1][0].path) - 1, 0)
            shared = _shared([groups[-1][0].path[:parent], section.path])
            if length + own <= limit and len(shared) == parent:
                groups[-1].append(section)
                length += own
                continue
        groups.append([section])
        length = own
    return groups


def _shared(paths: list[tuple[str, ...]]) -> tuple[str, ...]:
    """Return the headings at the start of all paths."""
    same = 0
    for names in zip(*paths, strict=False):
        if len(set(names)) > 1:
            break
        same += 1
    return paths[0][:same]


def _part(section: _Section, above: tuple[str, ...]) -> str:
    return f"{' > '.join(section.path[len(above) :])}\n{section.text}".strip()
