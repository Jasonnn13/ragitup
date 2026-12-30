"""Reads the emails in one folder of a mailbox over IMAP. Nothing in the mailbox is changed."""

import imaplib
import re
import socket
import ssl
from base64 import b64encode
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Any

from ragitup.knowledge.parsing import UnreadableFile, open_email
from ragitup.knowledge.service import MAX_FILE_BYTES
from ragitup.sources.network import checked_address
from ragitup.sources.origin import Content, Listing, Page, PageGone, SourceError

SECONDS = 60
# An email never changes, so it is read only once.
VERSION = "1"


class Mailbox:
    def __init__(
        self,
        host: str,
        account: str,
        password: str,
        folder: str,
        limit: int,
        private_sites: tuple[str, ...],
    ) -> None:
        self._host = host
        self._account = account
        self._password = password
        self._folder = folder
        self._limit = limit
        self._private_sites = private_sites
        self._connection: _Connection | None = None
        self._listed: set[str] = set()

    def test(self) -> str:
        listing = self.list_pages()
        count = len(listing.pages)
        if not listing.complete:
            return f"It works. The newest {count:,} emails are read."
        return f"It works. Found {count:,} {'email' if count == 1 else 'emails'}."

    def list_pages(self) -> Listing:
        with _explained():
            connection = self._open()
            status, data = connection.select(_folder_name(self._folder), readonly=True)
            if status != "OK":
                raise SourceError(f"There is no folder with the name {self._folder}.")
            total = int(data[0] or 0)
            validity = connection.response("UIDVALIDITY")[1][0] or b"0"
            first = max(total - self._limit, 0) + 1
            numbers = []
            if total:
                numbers = _command(connection, "SEARCH", f"{first}:*", "UNDELETED")[0].split()
        # The numbers start again if the server had to rebuild the folder.
        ids = [f"{validity.decode()}-{number.decode()}" for number in reversed(numbers)]
        if not ids:
            raise SourceError(f"There are no emails in the folder {self._folder}.")
        self._listed = set(ids)
        pages = [Page(id, "", VERSION) for id in ids]
        return Listing(pages, total <= self._limit, self._limit, others_gone=True)

    def find(self, page_id: str) -> Page | None:
        """Keep an attachment while its email is there."""
        email_id = page_id.partition("/")[0]
        return Page(page_id, "", VERSION) if email_id in self._listed else None

    def read(self, page: Page) -> Content:
        email_id, _, position = page.id.partition("/")
        data = self._load(email_id.partition("-")[2])
        try:
            email = open_email(data)
        except UnreadableFile as error:
            raise SourceError(str(error)) from error
        if position:
            name, kind, content = email.files[int(position)]
            return Content(name, data=content, kind=kind)
        files = tuple(Page(f"{page.id}/{n}", "", VERSION) for n in range(len(email.files)))
        return Content(
            email.subject or "Email without a subject", data=data, kind="eml", files=files
        )

    def close(self) -> None:
        if self._connection is not None:
            with suppress(imaplib.IMAP4.error, OSError):
                self._connection.logout()
            self._connection = None

    def _open(self) -> "_Connection":
        if self._connection is None:
            address = checked_address(self._host, self._private_sites)
            connection = _Connection(self._host, address)
            self._connection = connection
            try:
                connection.login(self._account, self._password)
            except imaplib.IMAP4.abort:
                raise
            except imaplib.IMAP4.error as error:
                raise SourceError(
                    "The server did not accept the email address and password. Many providers"
                    " need an app password, or IMAP turned on in their settings."
                ) from error
        return self._connection

    def _load(self, number: str) -> bytes:
        with _explained():
            connection = self._open()
            size = re.search(rb"RFC822\.SIZE (\d+)", _fetched(connection, number, "RFC822.SIZE")[0])
            if size and int(size[1]) > MAX_FILE_BYTES:
                raise SourceError(f"It is larger than {MAX_FILE_BYTES // 1024**2} MB.")
            # PEEK leaves the email unread.
            return _fetched(connection, number, "BODY.PEEK[]")[1]


class _Connection(imaplib.IMAP4_SSL):
    """Connects to an address that was checked, and not to whatever the name leads to by then."""

    def __init__(self, host: str, address: str) -> None:
        self._address = address
        super().__init__(host, ssl_context=ssl.create_default_context(), timeout=SECONDS)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        plain = socket.create_connection((self._address, self.port), timeout)
        secure: ssl.SSLSocket = self.ssl_context.wrap_socket(plain, server_hostname=self.host)
        return secure

    def read(self, size: int) -> bytes:
        if size > MAX_FILE_BYTES:
            raise self.abort("The answer is too large.")
        return super().read(size)


@contextmanager
def _explained() -> Iterator[None]:
    try:
        yield
    except (imaplib.IMAP4.error, OSError) as error:
        raise SourceError("The mail server could not be reached, or stopped answering.") from error


def _command(connection: _Connection, *command: str) -> list[Any]:
    status, data = connection.uid(*command)
    if status != "OK":
        raise SourceError("The mail server refused to show the emails.")
    return data


def _fetched(connection: _Connection, number: str, part: str) -> tuple[bytes, bytes]:
    """Return what the server says about an email, and the content that belongs to it."""
    for item in _command(connection, "FETCH", number, f"({part})"):
        if isinstance(item, tuple):
            return item[0], item[1]
        if item and b"UID" in item:
            return item, b""
    raise PageGone


def _folder_name(name: str) -> str:
    """Write a name in the way of IMAP, which has an encoding of its own for other letters."""

    def encode(found: re.Match[str]) -> str:
        letters = b64encode(found[0].encode("utf-16-be")).rstrip(b"=").replace(b"/", b",")
        return f"&{letters.decode()}-"

    encoded = re.sub(r"[^\x20-\x7e]+", encode, name.replace("&", "&-"))
    return '"' + encoded.replace("\\", "\\\\").replace('"', '\\"') + '"'
