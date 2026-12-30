"""Finds the pages of a website by following its links, for websites without a sitemap."""

import hashlib
from collections import deque
from pathlib import PurePosixPath
from urllib.parse import urldefrag, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx

from ragitup.knowledge.webpage import MAX_ADDRESS
from ragitup.sources.download import Downloader
from ragitup.sources.origin import (
    MAX_FAILURES_IN_A_ROW,
    Content,
    Listing,
    Page,
    PageGone,
    SourceError,
    many_failures,
)
from ragitup.sources.website import Found, NotAPage, Website, require_success, website

MAX_ROBOTS_BYTES = 512 * 1024
# A calendar or a shop can have links without end that lead to nothing new.
REQUESTS_FOR_EACH_PAGE = 3
MAX_KNOWN_LINKS = 50_000
# Pages are kept from finding them until they are saved. After this, they are loaded twice.
MAX_KEPT_CHARACTERS = 50_000_000
NOT_PAGES = {
    *(".pdf", ".zip", ".gz", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".mp3"),
    *(".mp4", ".mov", ".webm", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".exe", ".dmg"),
    *(".css", ".xml", ".ics", ".woff", ".woff2"),
}


class Links:
    def __init__(
        self,
        downloader: Downloader,
        address: str,
        scope: str,
        limit: int,
        private_sites: tuple[str, ...],
    ) -> None:
        self._downloader = downloader
        self._website = Website(downloader, address, private_sites)
        self._start = address  # Decides how addresses are written.
        self._start = self._tidy(address) or address
        self._scope = self._tidy(scope) or scope
        self._limit = limit
        self._room = limit
        self._rules = RobotFileParser()
        self._kept: dict[str, Content | str] = {}

    def test(self) -> str:
        self._read_rules()
        links = {url for link in self._read_start().links if (url := self._tidy(link))}
        count = sum(self._may_read(url) for url in links - {self._start})
        if not count:
            return "It works, but this page has no links to other pages that may be read."
        pages = "page" if count == 1 else "pages"
        return f"It works. The first page leads to {count:,} other {pages}."

    def list_pages(self) -> Listing:
        self._read_rules()
        waiting = deque([self._start])
        known = {self._start}
        texts: set[bytes] = set()
        pages: list[Page] = []
        kept = requests = failures = 0
        while waiting and len(pages) < self._limit:
            if requests == self._limit * REQUESTS_FOR_EACH_PAGE:
                break
            requests += 1
            self._downloader.pause(0)
            url = waiting.popleft()
            try:
                found = self._read_start() if url == self._start else self._website.read(url)
            except (PageGone, NotAPage):
                continue
            except SourceError as error:
                if url == self._start:
                    raise
                failures += 1
                if failures == MAX_FAILURES_IN_A_ROW:
                    raise many_failures(f"{url}: {error}") from error
                self._kept[url] = str(error)  # The error itself would keep the whole answer.
                pages.append(Page(url, url))
                continue
            failures = 0
            final = self._tidy(found.url)
            if final is None:
                continue
            moved = final != url and url != self._start
            if moved and (final in known or not self._may_read(final)):
                continue
            known.add(final)
            for link in map(self._tidy, found.links):
                if link and link not in known and len(known) < MAX_KNOWN_LINKS:
                    known.add(link)
                    if self._may_read(link):
                        waiting.append(link)
            # Many websites show one page at several addresses.
            digest = hashlib.sha256(found.text.encode(errors="replace")).digest()
            if not found.text or digest in texts or not final.startswith(self._scope):
                continue
            texts.add(digest)
            content = found.content()
            kept += len(content.title) + len(content.text)
            if kept < MAX_KEPT_CHARACTERS:
                self._kept[final] = content
            pages.append(Page(final, final))
        if not pages:
            where = f" that begin with {self._scope}" if self._scope else ""
            raise SourceError(
                f"No pages with text were found{where}. The website may need a browser to show"
                " its text."
            )
        self._room = self._limit - len(pages)
        return Listing(pages, not waiting, self._limit, others_gone=True)

    def find(self, page_id: str) -> Page | None:
        """Keep a page that no link leads to any more, unless there are too many pages."""
        if self._room <= 0 or self._tidy(page_id) != page_id or not self._may_read(page_id):
            return None
        self._room -= 1
        return Page(page_id, page_id)

    def read(self, page: Page) -> Content:
        kept = self._kept.pop(page.id, None)
        if isinstance(kept, str):
            raise SourceError(kept)
        if kept:
            return kept
        found = self._website.read(page.url)
        if self._tidy(found.url) != page.id:
            raise PageGone  # It moved, and is read at its new address.
        return found.content()

    def _read_start(self) -> Found:
        if not self._rules.can_fetch("RagItUp", self._start):
            raise SourceError(
                "This website does not want programs to read this page. Its robots.txt says so."
            )
        try:
            return self._website.read(self._start)
        except PageGone as error:
            raise SourceError(f"There is no page at {self._start}.") from error

    def _read_rules(self) -> None:
        address = urlunsplit((*urlsplit(self._start)[:2], "/robots.txt", "", ""))
        _, reply = self._website.fetch(address, MAX_ROBOTS_BYTES)
        if 400 <= reply.status < 500:
            self._rules.parse([])
            return
        require_success(reply)
        self._rules.parse(reply.body.decode(errors="replace").splitlines())

    def _may_read(self, url: str) -> bool:
        return (
            url.startswith(self._scope)
            and PurePosixPath(urlsplit(url).path).suffix.lower() not in NOT_PAGES
            and self._rules.can_fetch("RagItUp", url)
        )

    def _tidy(self, url: str) -> str | None:
        """Return the one way in which an address of this website is written, or None."""
        if website(url) != website(self._start):
            return None
        try:
            _, _, path, query, _ = urlsplit(str(httpx.URL(urldefrag(url)[0])))
        except (httpx.InvalidURL, ValueError):
            return None
        scheme, host = urlsplit(self._start)[:2]
        tidy = urlunsplit((scheme, host, path or "/", query, ""))
        return tidy if len(tidy) <= MAX_ADDRESS else None
