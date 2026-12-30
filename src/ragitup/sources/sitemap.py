"""Reads the pages of a website that are listed in its sitemap."""

import html
import re
import zlib
from urllib.parse import urldefrag

from ragitup.sources.download import Downloader
from ragitup.sources.origin import MAX_PAGES, Content, Listing, Page, SourceError
from ragitup.sources.website import Website, require_success, website

MAX_SITEMAPS = 50
MAX_SITEMAP_BYTES = 10 * 1024 * 1024
# A pattern instead of an XML parser, because XML can be built to expand without limit.
_LOCATION = re.compile(r"<loc>\s*(?:<!\[CDATA\[)?([^<\]]+)")


class Sitemap:
    def __init__(
        self, downloader: Downloader, address: str, scope: str, private_sites: tuple[str, ...]
    ) -> None:
        self._website = Website(downloader, address, private_sites)
        self._address = address
        self._scope = scope

    def test(self) -> str:
        return self.list_pages().describe()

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
        return self._website.read(page.url).content()

    def _usable(self, text: str) -> dict[str, None]:
        """Return the addresses in a sitemap that may be read, in order and without repetition."""
        return {
            url: None
            for url in _locations(text)
            if website(url) == website(self._address) and url.startswith(self._scope)
        }

    def _read_sitemap(self, url: str) -> str:
        _, reply = self._website.fetch(url, MAX_SITEMAP_BYTES)
        if reply.status in {404, 410}:
            raise SourceError(f"There is no sitemap at {url}.")
        require_success(reply)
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


def _locations(text: str) -> list[str]:
    return [urldefrag(html.unescape(found.strip()))[0] for found in _LOCATION.findall(text)]


def _unpack(data: bytes) -> bytes:
    unpacker = zlib.decompressobj(wbits=31)
    try:
        body = unpacker.decompress(data, MAX_SITEMAP_BYTES)
    except zlib.error as error:
        raise SourceError("The sitemap is damaged and cannot be read.") from error
    if unpacker.unconsumed_tail:
        raise SourceError("The sitemap is too large once unpacked.")
    return body
