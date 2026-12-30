"""Reads the files in a Google Drive folder. Only this module talks to Google Drive.

It signs in as a service account, an account for programs with which people share the folder.
"""

import json
import re
import time
from base64 import urlsafe_b64encode
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from ragitup.knowledge.parsing import KINDS
from ragitup.knowledge.service import MAX_FILE_BYTES
from ragitup.sources.download import Downloader, Reply
from ragitup.sources.origin import MAX_PAGES, Content, Listing, Page, PageGone, SourceError

API = "https://www.googleapis.com/drive/v3/files"
TOKENS = "https://oauth2.googleapis.com/token"
READ_ONLY = "https://www.googleapis.com/auth/drive.readonly"
MAX_LIST_BYTES = 20 * 1024 * 1024
MAX_REQUESTS = 500
# Access ends after an hour.
TOKEN_SECONDS = 50 * 60
FOLDER = "application/vnd.google-apps.folder"
_OFFICE = "application/vnd.openxmlformats-officedocument."
# Google's own files have no content to load, but can be turned into Office files.
EXPORTS = {
    "application/vnd.google-apps.document": ("docx", f"{_OFFICE}wordprocessingml.document"),
    "application/vnd.google-apps.spreadsheet": ("xlsx", f"{_OFFICE}spreadsheetml.sheet"),
    "application/vnd.google-apps.presentation": ("pptx", f"{_OFFICE}presentationml.presentation"),
}
UNREADABLE = "Google Drive sent an answer that could not be read."


def folder_id(address: str) -> str | None:
    """Return the ID in the address of a folder, or None if it is not one."""
    try:
        parts = urlsplit(address)
    except ValueError:
        return None
    found = re.fullmatch(r"/drive/(?:u/\d+/)?folders/([\w-]{10,100})/?", parts.path, re.ASCII)
    is_drive = parts.scheme == "https" and parts.netloc == "drive.google.com"
    return found[1] if is_drive and found else None


def read_key(text: str) -> tuple[str, rsa.RSAPrivateKey]:
    """Return the account and key in the file that Google creates. Raise ValueError if broken."""
    try:
        details = json.loads(text)
        key = serialization.load_pem_private_key(details["private_key"].encode(), None)
        account = str(details["client_email"])
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError from error
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError
    return account, key


class Drive:
    def __init__(self, downloader: Downloader, address: str, key: str) -> None:
        folder = folder_id(address)
        try:
            self._account, self._key = read_key(key)
        except ValueError as error:
            raise SourceError("The saved key cannot be read. Enter it again.") from error
        if folder is None:
            raise SourceError("This is not the address of a Google Drive folder.")
        self._folder = folder
        self._downloader = downloader
        self._token = ""
        self._token_ends = 0.0
        # The name and type of each file, and the type that Google has to turn it into.
        self._files: dict[str, tuple[str, str, str | None]] = {}

    def test(self) -> str:
        return self.list_pages().describe()

    def list_pages(self) -> Listing:
        pages: dict[str, Page] = {}
        folders = {self._folder}
        waiting: list[tuple[str, str | None]] = [(self._folder, None)]
        for _ in range(MAX_REQUESTS):
            if not waiting or len(pages) > MAX_PAGES:
                break
            folder, cursor = waiting.pop()
            params = {
                "q": f"'{folder}' in parents and trashed = false",
                "fields": "nextPageToken,files(id,name,mimeType,modifiedTime,webViewLink)",
                "pageSize": "1000",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if cursor:
                params["pageToken"] = cursor
            answer = _parsed(self._request("", params, MAX_LIST_BYTES))
            try:
                if answer.get("nextPageToken"):
                    waiting.append((folder, str(answer["nextPageToken"])))
                for item in answer["files"]:
                    if item["mimeType"] == FOLDER:
                        if item["id"] not in folders and re.fullmatch(r"[\w-]+", item["id"]):
                            folders.add(item["id"])
                            waiting.append((item["id"], None))
                    elif page := self._page(item):
                        pages[page.id] = page
            except (KeyError, TypeError) as error:
                raise SourceError(UNREADABLE) from error
        if not pages:
            raise SourceError(
                f"There are no files in this folder that can be read. Is it shared with"
                f" {self._account}?"
            )
        complete = not waiting and len(pages) <= MAX_PAGES
        return Listing(list(pages.values())[:MAX_PAGES], complete)

    def find(self, page_id: str) -> Page | None:
        # The folders list all of their files.
        return None

    def read(self, page: Page) -> Content:
        name, kind, export = self._files[page.id]
        if export:
            reply = self._request(f"/{page.id}/export", {"mimeType": export}, MAX_FILE_BYTES)
        else:
            params = {"alt": "media", "supportsAllDrives": "true"}
            reply = self._request(f"/{page.id}", params, MAX_FILE_BYTES)
        return Content(name, data=reply.body, kind=kind)

    def _page(self, item: dict[str, Any]) -> Page | None:
        """Read the details of a file. Return None if its type cannot be read."""
        name, mime = str(item["name"]), item["mimeType"]
        kind, export = EXPORTS.get(mime, (None, None))
        if kind is None:
            kind = KINDS.get(PurePosixPath(name).suffix.lower())
        if kind is None and mime == "application/pdf":
            kind = "pdf"
        if kind is None or not re.fullmatch(r"[\w-]+", item["id"]):
            return None
        self._files[item["id"]] = name, kind, export
        link = str(item.get("webViewLink") or "")
        # A new name alone does not always change the time.
        version = f"{item['modifiedTime']} {name}"
        return Page(item["id"], link if link.startswith("https://") else "", version)

    def _request(self, path: str, params: dict[str, str], max_bytes: int) -> Reply:
        headers = {"Authorization": f"Bearer {self._access()}"}
        reply = self._downloader.fetch("GET", API + path, max_bytes, params=params, headers=headers)
        if reply.status == 200:
            return reply
        found = re.search(rb'"reason":\s*"(\w+)"', reply.body)
        reason = found[1].decode() if found else ""
        if reason == "accessNotConfigured":
            raise SourceError(
                "The Google Drive API is not turned on in the Google Cloud project of this key."
            )
        if reason == "exportSizeLimitExceeded":
            raise SourceError("Google does not hand out its own files that are larger than 10 MB.")
        if reply.status == 404 and path:
            raise PageGone
        if reply.status in {401, 403, 404} and not path:
            raise SourceError(f"This folder is not shared with {self._account}.")
        raise SourceError(
            f"Google Drive answered with an error (HTTP {reply.status} {reason}). Try again later."
        )

    def _access(self) -> str:
        """Return a token that lasts for some minutes at least."""
        now = time.time()
        if now < self._token_ends:
            return self._token
        claims = {
            "iss": self._account,
            "scope": READ_ONLY,
            "aud": TOKENS,
            "iat": int(now),
            "exp": int(now) + 3600,
        }
        signed = f"{_encoded({'alg': 'RS256', 'typ': 'JWT'})}.{_encoded(claims)}"
        signature = self._key.sign(signed.encode(), padding.PKCS1v15(), hashes.SHA256())
        data = {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": f"{signed}.{urlsafe_b64encode(signature).rstrip(b'=').decode()}",
        }
        reply = self._downloader.fetch("POST", TOKENS, MAX_LIST_BYTES, data=data)
        if reply.status in {400, 401}:
            raise SourceError(
                "Google did not accept the key. It may have been deleted, or the clock of this"
                " computer is wrong."
            )
        if reply.status != 200:
            raise SourceError(f"Google answered with an error (HTTP {reply.status}).")
        token = _parsed(reply).get("access_token")
        if not isinstance(token, str):
            raise SourceError(UNREADABLE)
        self._token, self._token_ends = token, now + TOKEN_SECONDS
        return token


def _encoded(value: dict[str, Any]) -> str:
    return urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()


def _parsed(reply: Reply) -> dict[str, Any]:
    try:
        answer = json.loads(reply.body)
    except ValueError as error:
        raise SourceError(UNREADABLE) from error
    if not isinstance(answer, dict):
        raise SourceError(UNREADABLE)
    return answer
