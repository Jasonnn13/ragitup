"""Reads the pages of a website that are listed in its sitemap."""

import codecs
import html
import re
import zlib
from urllib.parse import urldefrag, urljoin, urlsplit

from ragitup.sources.download import Downloader, Reply
from ragitup.sources.html import read_html
from ragitup.sources.network import pinned_request
from ragitup.sources.origin import MAX_PAGES, Content, Listing, Page, PageGone, SourceError

MAX_SITEMAPS = 50
MAX_SITEMAP_BYTES = 10 * 1024 * 1024
MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
# Python knows many more, and some of those are very slow for long texts.
_WEB_ENCODING = re.compile(
    r"utf-8|utf-16(-[lb]e)?|ascii|iso8859-\d+|cp125\d|cp874|cp949|koi8-[ru]|mac-roman"
    r"|shift_jis|euc_jp|euc_kr|iso2022_jp|gb2312|gbk|gb18030|big5"
)
# A pattern instead of an XML parser, because XML can be built to expand without limit.
_LOCATION = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?([^<\]]+)")


class Sitemap:
    def __init__(
        self, downloader: Downloader, address: str, scope: str, private_sites: tuple[str, ...]
    ) -> None:
        """private_sites are host names that may be in a private network."""
        self._downloader = downloader
        self._address = address
        self._scope = scope
        self._private_sites = private_sites

    def list_pages(self) -> Listing:
        text = self._read_sitemap(self._address)
        if "<sitemapindex" not in text:
            found, complete = self._usable(text), True
        else:
            children = _locations(text)
            complete = len(children) <= MAX_SITEMAPS
            found = {}
            for url in children[:MAX_SITEMAPS]:
                if len(found) > MAX_PAGES:
                    break
                if website(url) == website(self._address):
                    found |= self._usable(self._read_sitemap(url))
        if not found:
            where = f" that begin with {self._scope}" if self._scope else " of this website"
            raise SourceError(f"The sitemap lists no pages{where}.")
        pages = [Page(id=url, url=url) for url in list(found)[:MAX_PAGES]]
        return Listing(pages, complete and len(found) <= MAX_PAGES)

    def find(self, page_id: str) -> Page | None:
        # The sitemap decides which pages exist.
        return None

    def read(self, page: Page) -> Content:
        reply = self._fetch(page.url, MAX_PAGE_BYTES)
        if reply.status in {404, 410}:
            raise PageGone
        _require_success(reply)
        kind = reply.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind == "text/plain":
            content = Content("", _decode(reply).strip())
        elif kind in {"text/html", "application/xhtml+xml"}:
            content = read_html(_decode(reply))
        else:
            raise SourceError("This is not a web page.")
        if not content.text:
            raise SourceError("No text was found. The page may need a browser to show its text.")
        return Content(content.title or page.url, content.text)

    def _usable(self, text: str) -> dict[str, None]:
        """Return the addresses in a sitemap that may be read, in order and without repetition."""
        return {
            url: None
            for url in _locations(text)
            if website(url) == website(self._address) and url.startswith(self._scope)
        }

    def _read_sitemap(self, url: str) -> str:
        reply = self._fetch(url, MAX_SITEMAP_BYTES)
        if reply.status in {404, 410}:
            raise SourceError(f"There is no sitemap at {url}.")
        _require_success(reply)
        body = reply.body
        if body.startswith(b"\x1f\x8b"):
            body = _unpack(body)
        text = body.decode(errors="replace")
        if "<urlset" not in text and "<sitemapindex" not in text:
            raise SourceError(
                f"{url} is not a sitemap. Most websites have it at an address like"
                " https://www.example.com/sitemap.xml."
            )
        return text

    def _fetch(self, url: str, max_bytes: int) -> Reply:
        for _ in range(MAX_REDIRECTS):
            pinned, options = pinned_request(url, self._private_sites)
            reply = self._downloader.fetch("GET", pinned, max_bytes, **options)
            if reply.status not in {301, 302, 303, 307, 308}:
                return reply
            try:
                url = urljoin(url, reply.headers.get("location", ""))
            except ValueError:
                url = ""
            if website(url) != website(self._address):
                raise SourceError("The address leads to a different website.")
        raise SourceError("The address leads from one page to the next without end.")


def website(url: str) -> tuple[str, int | None] | None:
    """Return the host and port, treating www.example.com as example.com. None if unusable."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not host or "@" in parts.netloc:
        return None
    return host.removeprefix("www."), port


def _locations(text: str) -> list[str]:
    return [urldefrag(html.unescape(found.strip()))[0] for found in _LOCATION.findall(text)]


def _require_success(reply: Reply) -> None:
    if not 200 <= reply.status < 300:
        raise SourceError(f"The website answered with an error (HTTP {reply.status}).")


def _unpack(data: bytes) -> bytes:
    unpacker = zlib.decompressobj(wbits=31)
    try:
        body = unpacker.decompress(data, MAX_SITEMAP_BYTES)
    except zlib.error as error:
        raise SourceError("The sitemap is damaged and cannot be read.") from error
    if unpacker.unconsumed_tail:
        raise SourceError("The sitemap is too large once unpacked.")
    return body


def _decode(reply: Reply) -> str:
    pattern = r"""charset=["']?([\w-]+)"""
    start = reply.body[:2048].decode("latin-1")
    found = re.search(pattern, reply.headers.get("content-type", ""), re.I) or re.search(
        pattern, start, re.I
    )
    try:
        name = codecs.lookup(found[1]).name if found else "utf-8"
    except LookupError:
        name = "utf-8"
    return reply.body.decode(name if _WEB_ENCODING.fullmatch(name) else "utf-8", errors="replace")
