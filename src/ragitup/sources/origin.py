"""What every kind of data source offers to the sync."""

from dataclasses import dataclass
from typing import Protocol

MAX_PAGES = 2000
# After this many failures in a row, the source itself has a problem.
MAX_FAILURES_IN_A_ROW = 10


class SourceError(Exception):
    """A page or a whole source could not be read. The message is shown on the page."""


class PageGone(Exception):
    """The page no longer exists at the source."""


@dataclass(frozen=True)
class Page:
    id: str
    url: str
    # A page with the same version as last time is not read again. None means: always read it.
    version: str | None = None


@dataclass(frozen=True)
class Listing:
    pages: list[Page]
    # False if there were more pages than the limit.
    complete: bool
    limit: int = MAX_PAGES
    # True if a page that is neither listed nor found is gone, even if the list is not complete.
    others_gone: bool = False

    def describe(self) -> str:
        count = len(self.pages)
        if not self.complete:
            return f"It works. There are more than {count:,} pages, and only that many are read."
        return f"It works. Found {count:,} {'page' if count == 1 else 'pages'}."


@dataclass(frozen=True)
class Content:
    title: str
    text: str = ""
    # If the content is a file instead of a text, and its type.
    data: bytes | None = None
    kind: str = "txt"
    # Files that belong to this page. They are read like pages.
    files: tuple[Page, ...] = ()


class Origin(Protocol):
    def test(self) -> str:
        """Say what was found, in seconds. Raise SourceError if the source does not work."""

    def list_pages(self) -> Listing:
        """Raise SourceError if there are none, so a broken source never looks like an empty one."""

    def find(self, page_id: str) -> Page | None:
        """Look for a page that was not listed. Return None if it is really gone."""

    def read(self, page: Page) -> Content:
        """Raise PageGone or SourceError if the page cannot be read."""


def many_failures(problem: str) -> SourceError:
    return SourceError(
        f"Stopped, because {MAX_FAILURES_IN_A_ROW} pages in a row could not be read. {problem}"
    )
