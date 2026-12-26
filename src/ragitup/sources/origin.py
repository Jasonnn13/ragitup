"""What every kind of data source offers to the sync."""

from dataclasses import dataclass
from typing import Protocol

MAX_PAGES = 2000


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


@dataclass(frozen=True)
class Content:
    title: str
    text: str


class Origin(Protocol):
    def list_pages(self) -> Listing:
        """Raise SourceError if there are none, so a broken source never looks like an empty one."""

    def find(self, page_id: str) -> Page | None:
        """Look for a page that was not listed. Return None if it is really gone."""

    def read(self, page: Page) -> Content:
        """Raise PageGone or SourceError if the page cannot be read."""
