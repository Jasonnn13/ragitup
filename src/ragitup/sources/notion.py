"""Reads the pages that a Notion connection has access to. Only this module talks to Notion."""

import json
import re
import time
from datetime import UTC, datetime
from typing import Any

from ragitup.sources.download import Downloader, Reply
from ragitup.sources.origin import MAX_PAGES, Content, Listing, Page, PageGone, SourceError

BASE_URL = "https://api.notion.com/v1"
VERSION = "2026-12-01"
MAX_BYTES = 20 * 1024 * 1024
# A very long page arrives in parts. This many of them are read.
MAX_PARTS = 50
UNREADABLE = "Notion sent an answer that could not be read."


class Notion:
    def __init__(self, downloader: Downloader, token: str) -> None:
        self._downloader = downloader
        self._token = token
        self._titles: dict[str, str] = {}

    def test(self) -> str:
        return self.list_pages().describe()

    def list_pages(self) -> Listing:
        pages: dict[str, Page] = {}
        cursor = None
        while len(pages) <= MAX_PAGES:
            body: dict[str, Any] = {
                "filter": {"property": "object", "value": "page"},
                "page_size": 100,
            }
            if cursor:
                body["start_cursor"] = cursor
            answer = self._request("POST", "/search", json=body)
            for item in _get(answer, "results", list):
                if page := self._page(item):
                    pages[page.id] = page
            cursor = answer.get("next_cursor")
            if not cursor:
                break
        if not pages:
            raise SourceError(
                "Notion shares no pages with this connection. Give it access to some pages first."
                " A new permission can take a few minutes to work."
            )
        return Listing(list(pages.values())[:MAX_PAGES], len(pages) <= MAX_PAGES)

    def find(self, page_id: str) -> Page | None:
        # Notion does not promise that its search returns every page.
        try:
            return self._page(self._request("GET", f"/pages/{page_id}"))
        except PageGone:
            return None

    def read(self, page: Page) -> Content:
        answer = self._request("GET", f"/pages/{page.id}/markdown")
        parts = [_get(answer, "markdown", str)]
        if answer.get("truncated"):
            for block_id in _get(answer, "unknown_block_ids", list)[:MAX_PARTS]:
                try:
                    part = self._request("GET", f"/pages/{block_id}/markdown")
                except PageGone:  # Also used for parts the connection may not see.
                    continue
                parts.append(_get(part, "markdown", str))
        return Content(self._titles.get(page.id, "Untitled"), plain_text("\n".join(parts)))

    def _page(self, item: Any) -> Page | None:
        """Read a page object. Return None if the page is in the trash."""
        try:
            if item["in_trash"]:
                return None
            titles = [p["title"] for p in item["properties"].values() if p.get("type") == "title"]
            title = "".join(part["plain_text"] for part in titles[0]) if titles else ""
            self._titles[item["id"]] = title.strip() or "Untitled"
            edited = item["last_edited_time"]
            age = time.time() - datetime.fromisoformat(edited).astimezone(UTC).timestamp()
            # Notion rounds this time to the minute, so a recent page can change without a trace.
            return Page(str(item["id"]), str(item["url"]), edited if age > 120 else None)
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise SourceError(UNREADABLE) from error

    def _request(self, method: str, path: str, **options: Any) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._token}", "Notion-Version": VERSION}
        reply = self._downloader.fetch(
            method, BASE_URL + path, MAX_BYTES, headers=headers, **options
        )
        _check(reply)
        try:
            answer = json.loads(reply.body)
        except ValueError as error:
            raise SourceError(UNREADABLE) from error
        if not isinstance(answer, dict):
            raise SourceError(UNREADABLE)
        return answer


def plain_text(markdown: str) -> str:
    """Remove Notion's tags and the addresses of links and pictures, but not from code."""
    lines = []
    in_code = False
    for line in markdown.split("\n"):
        if line.strip().startswith("```"):
            in_code = not in_code
        elif not in_code:
            line = re.sub(r"!?\[([^\[\]]*)\]\([^()\s]*\)", r"\1", line)
            line = re.sub(r'<date start="([^"]*)"(?: end="([^"]*)")?[^<>]*>', _dates, line)
            line = re.sub(r"</t[dh]>", "\t", line)
            line = re.sub(r"(?<!\\)</?[a-zA-Z][^<>]*>", "", line)
            line = line.replace("\\<", "<").rstrip()
        lines.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _dates(found: re.Match[str]) -> str:
    return " to ".join(date for date in found.groups() if date)


def _get(answer: dict[str, Any], name: str, kind: type) -> Any:
    value = answer.get(name)
    if not isinstance(value, kind):
        raise SourceError(UNREADABLE)
    return value


def _check(reply: Reply) -> None:
    if reply.status == 404:
        raise PageGone
    if reply.status == 401:
        raise SourceError("Notion did not accept the token. Copy it again from your connection.")
    if reply.status == 403:
        raise SourceError(
            "The Notion connection may not read content. Allow “Read content” in its settings."
        )
    if reply.status != 200:
        raise SourceError(f"Notion answered with an error (HTTP {reply.status}). Try again later.")
