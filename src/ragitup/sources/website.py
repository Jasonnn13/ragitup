"""Fetches the pages of one website, and never those of another one."""

from contextlib import suppress
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from ragitup.knowledge.webpage import BrokenWebPage, WebPage, decode_html, read_html
from ragitup.sources.download import Downloader, Reply
from ragitup.sources.network import pinned_request
from ragitup.sources.origin import Content, PageGone, SourceError

MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_TITLE = 1000


class NotAPage(SourceError):
    """The address leads to a file of another type."""


@dataclass(frozen=True)
class Found:
    # After redirects.
    url: str
    title: str
    text: str
    links: list[str] = field(default_factory=list)

    def content(self) -> Content:
        if not self.text:
            raise SourceError("No text was found. The page may need a browser to show its text.")
        return Content(self.title[:MAX_TITLE] or self.url, self.text)


class Website:
    def __init__(
        self, downloader: Downloader, address: str, private_sites: tuple[str, ...]
    ) -> None:
        """private_sites are host names that may be in a private network."""
        self._downloader = downloader
        self._address = address
        self._private_sites = private_sites

    def read(self, url: str) -> Found:
        """Raise PageGone or SourceError if this is not a web page."""
        url, reply = self.fetch(url, MAX_PAGE_BYTES)
        if reply.status in {404, 410}:
            raise PageGone
        require_success(reply)
        content_type = reply.headers.get("content-type", "")
        kind = content_type.split(";")[0].strip().lower()
        if kind not in {"text/plain", "text/html", "application/xhtml+xml"}:
            raise NotAPage("This is not a web page.")
        text = decode_html(reply.body, content_type)
        if kind == "text/plain":
            return Found(url, "", text.strip())
        try:
            page = read_html(text)
        except BrokenWebPage as error:
            raise SourceError(str(error)) from error
        return Found(url, page.title, page.text, _absolute(url, page))

    def fetch(self, url: str, max_bytes: int) -> tuple[str, Reply]:
        """Return the answer and the address it came from, after redirects."""
        for _ in range(MAX_REDIRECTS):
            pinned, options = pinned_request(url, self._private_sites)
            reply = self._downloader.fetch("GET", pinned, max_bytes, **options)
            if reply.status not in {301, 302, 303, 307, 308}:
                return url, reply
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


def _absolute(url: str, page: WebPage) -> list[str]:
    found = []
    for link in page.links:
        with suppress(ValueError):
            found.append(urljoin(urljoin(url, page.base), link.strip()))
    return found


def require_success(reply: Reply) -> None:
    if not 200 <= reply.status < 300:
        raise SourceError(f"The website answered with an error (HTTP {reply.status}).")
