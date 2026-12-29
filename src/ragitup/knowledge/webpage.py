"""Takes the readable text out of a web page."""

import codecs
import re
from dataclasses import dataclass
from html.parser import HTMLParser

# Repeated on every page of a website, or not text for readers.
SKIPPED = {
    "aside", "button", "dialog", "footer", "header", "iframe", "nav", "noscript", "script",
    "select", "style", "svg", "template",
}  # fmt: skip
# Inside the main part of a page, these hold its own heading and closing words.
KEPT_IN_MAIN = {"aside", "footer", "header"}
INLINE = {
    "a", "abbr", "b", "cite", "code", "del", "em", "font", "i", "img", "ins", "kbd", "label",
    "mark", "q", "s", "samp", "small", "span", "strong", "sub", "sup", "time", "u", "var", "wbr",
}  # fmt: skip
# Python knows many more, and some of those are very slow for long texts.
_WEB_ENCODING = re.compile(
    r"utf-8|utf-16(-[lb]e)?|ascii|iso8859-\d+|cp125\d|cp874|cp949|koi8-[ru]|mac-roman"
    r"|shift_jis|euc_jp|euc_kr|iso2022_jp|gb2312|gbk|gb18030|big5"
)


class BrokenWebPage(Exception):
    """The page cannot be read. The message is shown on the page."""


@dataclass(frozen=True)
class WebPage:
    title: str
    text: str


def decode_html(data: bytes, content_type: str = "") -> str:
    """Decode a page with the encoding that the server or the page itself states."""
    pattern = r"""charset=["']?([\w-]+)"""
    start = data[:2048].decode("latin-1")
    found = re.search(pattern, content_type, re.I) or re.search(pattern, start, re.I)
    try:
        name = codecs.lookup(found[1]).name if found else "utf-8"
    except LookupError:
        name = "utf-8"
    return data.decode(name if _WEB_ENCODING.fullmatch(name) else "utf-8", errors="replace")


def read_html(html: str) -> WebPage:
    reader = _Reader()
    try:
        reader.feed(html)
        reader.close()
    except AssertionError as error:  # Raised by the standard library for some broken markup.
        raise BrokenWebPage("This web page is damaged and cannot be read.") from error
    text = _tidy(reader.main) or _tidy(reader.body)
    return WebPage(title=" ".join("".join(reader.title).split()), text=text)


def _tidy(pieces: list[str]) -> str:
    lines = (re.sub(r"[^\S\t]+", " ", line).strip() for line in "".join(pieces).split("\n"))
    return "\n".join(line for line in lines if line)


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title: list[str] = []
        self.body: list[str] = []
        self.main: list[str] = []
        self._skipping: list[str] = []
        self._in_title = False
        self._in_main = False
        self._preformatted = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            # Pictures can have titles too, so only the first one counts.
            self._in_title = not self.title
        elif tag in SKIPPED and not (self._in_main and tag in KEPT_IN_MAIN):
            self._skipping.append(tag)
        elif tag == "main" and not self._skipping:
            self._in_main = True
        elif tag == "pre":
            self._preformatted = True
        if tag not in INLINE and tag not in {"td", "th"}:
            self._add("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        elif tag in self._skipping:
            while self._skipping.pop() != tag:
                pass
        elif tag == "main":
            self._in_main = False
        elif tag == "pre":
            self._preformatted = False
        if tag in {"td", "th"}:
            self._add("\t")
        elif tag not in INLINE:
            self._add("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title.append(data)
        else:
            self._add(data if self._preformatted else re.sub(r"\s+", " ", data))

    def _add(self, text: str) -> None:
        if not self._skipping:
            (self.main if self._in_main else self.body).append(text)
