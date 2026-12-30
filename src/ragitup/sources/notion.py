"""Reads the pages that a Notion connection has access to. Only this module talks to Notion."""

import json
import re
import time
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit

from ragitup.knowledge.parsing import KINDS
from ragitup.knowledge.service import MAX_FILE_BYTES
from ragitup.sources.download import Downloader, Reply
from ragitup.sources.network import pinned_request
from ragitup.sources.origin import MAX_PAGES, Content, Listing, Page, PageGone, SourceError

BASE_URL = "https://api.notion.com/v1"
VERSION = "2026-12-01"
MAX_BYTES = 20 * 1024 * 1024
# A very long page arrives in parts. This many of them are read.
MAX_PARTS = 50
# To find the files of a page, which can be deep inside of lists and columns.
MAX_FILE_SEARCHES = 100
PAGES = {"child_page", "child_database"}
UNREADABLE = "Notion sent an answer that could not be read."


class Notion:
    def __init__(self, downloader: Downloader, token: str) -> None:
        self._downloader = downloader
        self._token = token
        self._titles: dict[str, str] = {}
        self._known: dict[str, Page | None] = {}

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
                    pages[page.id] = self._known[page.id] = page
            cursor = answer.get("next_cursor")
            if not cursor:
                break
        if not pages:
            raise SourceError(
                "Notion shares no pages with this connection. Give it access to some pages first."
                " A new permission can take a few minutes to work."
            )
        return Listing(list(pages.values())[:MAX_PAGES], len(pages) <= MAX_PAGES, MAX_PAGES)

    def find(self, page_id: str) -> Page | None:
        parent_id, _, block_id = page_id.partition("/")
        if parent_id not in self._known:
            # Notion does not promise that its search returns every page.
            try:
                self._known[parent_id] = self._page(self._request("GET", f"/pages/{parent_id}"))
            except PageGone:
                self._known[parent_id] = None
        parent = self._known[parent_id]
        return _file_page(parent, block_id) if parent and block_id else parent

    def read(self, page: Page) -> Content:
        _, _, block_id = page.id.partition("/")
        if block_id:
            return self._read_file(block_id)
        answer = self._request("GET", f"/pages/{page.id}/markdown")
        parts = [_get(answer, "markdown", str)]
        if answer.get("truncated"):
            for block_id in _get(answer, "unknown_block_ids", list)[:MAX_PARTS]:
                try:
                    part = self._request("GET", f"/pages/{block_id}/markdown")
                except PageGone:  # Also used for parts the connection may not see.
                    continue
                parts.append(_get(part, "markdown", str))
        text = "\n".join(parts)
        has_files = re.search(r"<(file|pdf)\b", text)
        files = [_file_page(page, id) for id in self._find_files(page.id)] if has_files else []
        title = self._titles.get(page.id, "Untitled")
        return Content(title, plain_text(text), files=tuple(files))

    def _find_files(self, page_id: str) -> list[str]:
        """Return the IDs of the blocks of a page that have a file of a usable type."""
        found: dict[str, None] = {}
        waiting: list[tuple[str, str | None]] = [(page_id, None)]
        for _ in range(MAX_FILE_SEARCHES):
            if not waiting:
                break
            parent_id, cursor = waiting.pop()
            params = {"page_size": "100"} | ({"start_cursor": cursor} if cursor else {})
            answer = self._request("GET", f"/blocks/{parent_id}/children", params=params)
            if answer.get("next_cursor"):
                waiting.append((parent_id, _get(answer, "next_cursor", str)))
            for block in _get(answer, "results", list):
                if _file_of(block):
                    found[_get(block, "id", str)] = None
                # Pages inside of this one are pages of their own.
                elif block.get("has_children") and block.get("type") not in PAGES:
                    waiting.append((_get(block, "id", str), None))
        return list(found)

    def _read_file(self, block_id: str) -> Content:
        # The address of a file ends after an hour, so it is always asked for again.
        block = self._request("GET", f"/blocks/{block_id}")
        file = _file_of(block)
        if file is None or block.get("in_trash"):
            raise PageGone
        name, kind, url = file
        # It can also be a file on any other server.
        pinned, options = pinned_request(url, ())
        reply = self._downloader.fetch("GET", pinned, MAX_FILE_BYTES, **options)
        if reply.status != 200:
            raise SourceError(f"The file {name} could not be loaded (HTTP {reply.status}).")
        return Content(name, data=reply.body, kind=kind)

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


def _file_page(page: Page, block_id: str) -> Page:
    """Describe a file. Changing it also changes the time of its page, which is the version."""
    return Page(f"{page.id}/{block_id}", f"{page.url}#{block_id.replace('-', '')}", page.version)


def _file_of(block: Any) -> tuple[str, str, str] | None:
    """Return the name, type and address of the file in a block, if its type can be read."""
    try:
        if block["type"] not in {"file", "pdf"}:
            return None
        details = block[block["type"]]
        url = str(details[details["type"]]["url"])
        name = str(details.get("name") or unquote(PurePosixPath(urlsplit(url).path).name))
    except (KeyError, TypeError, ValueError) as error:
        raise SourceError(UNREADABLE) from error
    kind = "pdf" if block["type"] == "pdf" else KINDS.get(PurePosixPath(name).suffix.lower())
    return (name or "File", kind, url) if kind else None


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
