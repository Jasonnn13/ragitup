"""Reads documents out of a GitHub repository. Only this module talks to GitHub."""

import json
import re
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from ragitup.knowledge.parsing import KINDS
from ragitup.knowledge.service import MAX_FILE_BYTES
from ragitup.sources.download import Downloader, Reply
from ragitup.sources.origin import MAX_PAGES, Content, Listing, Page, PageGone, SourceError

API = "https://api.github.com"
VERSION = "2026-03-10"
MAX_LIST_BYTES = 20 * 1024 * 1024
# Most pictures in a repository are logos and icons.
FILES = {ending: kind for ending, kind in KINDS.items() if kind != "picture"}
UNREADABLE = "GitHub sent an answer that could not be read."


def parse_address(address: str) -> tuple[str, str, str] | None:
    """Return the repository, branch and folder in the address of a GitHub page.

    An empty branch stands for the main one. Return None if this is not such an address.
    """
    try:
        parts = urlsplit(address)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc.lower() not in {"github.com", "www.github.com"}:
        return None
    pattern = r"/([\w.-]+)/([\w.-]+)(?:/tree/([^/]+)((?:/[^/]+)*))?/?"
    found = re.fullmatch(pattern, parts.path, re.ASCII)
    if not found or {".", ".."} & {found[1], found[2]}:
        return None
    repository = f"{found[1]}/{found[2].removesuffix('.git')}"
    return repository, unquote(found[3] or ""), unquote(found[4] or "").strip("/")


class GitHub:
    def __init__(self, downloader: Downloader, address: str, token: str) -> None:
        parsed = parse_address(address)
        if parsed is None:
            raise SourceError("This is not the address of a GitHub repository.")
        self._repository, self._branch, self._folder = parsed
        self._downloader = downloader
        self._token = token

    def test(self) -> str:
        return self.list_pages().describe()

    def list_pages(self) -> Listing:
        branch = self._branch or self._get_json("")["default_branch"]
        answer = self._get_json(f"/git/trees/{quote(str(branch), safe='')}?recursive=1")
        inside = f"{self._folder}/" if self._folder else ""
        start = f"https://github.com/{self._repository}/blob/{quote(str(branch))}/"
        pages = []
        try:
            for item in answer["tree"]:
                path = str(item["path"])
                # A link to another file has the mode 120000, and holds only a path.
                is_file = item["type"] == "blob" and item["mode"] != "120000"
                if is_file and path.startswith(inside) and _kind(path):
                    pages.append(Page(path, start + quote(path), str(item["sha"])))
            complete = not answer["truncated"] and len(pages) <= MAX_PAGES
        except (KeyError, TypeError) as error:
            raise SourceError(UNREADABLE) from error
        if not pages:
            where = f"the folder {self._folder}" if self._folder else "this repository"
            raise SourceError(
                f"There are no files in {where} that can be read. These can: {', '.join(FILES)}."
            )
        return Listing(pages[:MAX_PAGES], complete)

    def find(self, page_id: str) -> Page | None:
        # The list has every file.
        return None

    def read(self, page: Page) -> Content:
        kind = _kind(page.id)
        if kind is None:
            raise PageGone
        reply = self._request(f"/git/blobs/{page.version}", MAX_FILE_BYTES, "raw")
        return Content(page.id, data=reply.body, kind=kind)

    def _get_json(self, path: str) -> dict[str, Any]:
        reply = self._request(path, MAX_LIST_BYTES, "")
        try:
            answer = json.loads(reply.body)
        except ValueError as error:
            raise SourceError(UNREADABLE) from error
        if not isinstance(answer, dict):
            raise SourceError(UNREADABLE)
        return answer

    def _request(self, path: str, max_bytes: int, form: str) -> Reply:
        headers = {
            "Accept": f"application/vnd.github{'.' + form if form else ''}+json",
            "X-GitHub-Api-Version": VERSION,
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        url = f"{API}/repos/{self._repository}{path}"
        reply = self._downloader.fetch("GET", url, max_bytes, headers=headers)
        self._check(reply)
        return reply

    def _check(self, reply: Reply) -> None:
        if reply.status == 200:
            return
        if reply.status == 401:
            raise SourceError("GitHub did not accept the token. It may have ended.")
        limited = (
            reply.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in reply.headers
        )
        if reply.status == 429 or (reply.status == 403 and limited):
            advice = "Try again in an hour."
            if not self._token:
                advice = "Without a token it allows 60 an hour. Enter one, or try again later."
            raise SourceError(f"GitHub takes no more requests for now. {advice}")
        if reply.status in {403, 404}:
            advice = "Or it is private and needs a token."
            if self._token:
                advice = "Or the token may not read its contents."
            raise SourceError(f"GitHub knows no such repository or branch. {advice}")
        if reply.status == 409:
            raise SourceError("This repository is empty.")
        if reply.status in {301, 307}:
            raise SourceError("This repository has moved. Enter its new address.")
        raise SourceError(f"GitHub answered with an error (HTTP {reply.status}). Try again later.")


def _kind(path: str) -> str | None:
    return FILES.get(PurePosixPath(path).suffix.lower())
