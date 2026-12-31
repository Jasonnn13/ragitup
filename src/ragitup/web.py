"""Pieces shared by every page: templates, the database dependency and request checks."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Request
from fastapi.templating import Jinja2Templates

from ragitup.db import Connection

PACKAGE = Path(__file__).parent
templates = Jinja2Templates(directory=PACKAGE / "templates")

# Large enough for every form except the one for files.
MAX_BODY_BYTES = 1024 * 1024
# Three attached files, and the question.
MAX_QUESTION_BYTES = 31 * 1024 * 1024
# The same through the API, where files are Base64 and a third longer.
MAX_API_QUESTION_BYTES = 42 * 1024 * 1024
MAX_UPLOAD_BYTES = 500 * 1024 * 1024
MAX_BACKUP_BYTES = 50 * 1024 * 1024 * 1024


def content_policy(framed_by: str = "'none'") -> str:
    """Return the content rules for a page that only these sites may show in a frame."""
    return f"default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors {framed_by}"


SECURITY_HEADERS = {
    "Content-Security-Policy": content_policy(),
    "Referrer-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}


class RedirectTo(Exception):
    """Stops a request and sends the visitor to another page."""

    def __init__(self, url: str) -> None:
        self.url = url


def get_db(request: Request) -> Iterator[Connection]:
    with request.app.state.database.connection() as db:
        yield db


# Given back before the response is sent, because writing an answer can take minutes.
Db = Annotated[Connection, Depends(get_db, scope="function")]


def body_problem(request: Request) -> tuple[int, str] | None:
    """Refuse a request by its stated size, before any of it is read or stored."""
    if "transfer-encoding" in request.headers:
        return 411, "This request does not say how large it is."
    is_upload = re.fullmatch(r"/knowledge/\d+/files|/api/v1/files", request.url.path)
    limit = MAX_UPLOAD_BYTES if is_upload else MAX_BODY_BYTES
    if re.fullmatch(r"/chat/[\w-]+|/assistants/\d+/chat", request.url.path):
        limit = MAX_QUESTION_BYTES
    if request.url.path == "/api/v1/chat/completions":
        limit = MAX_API_QUESTION_BYTES
    if request.url.path == "/backup/restore":
        limit = MAX_BACKUP_BYTES
    # The server has already checked that this is a number and that the body is not longer.
    if int(request.headers.get("content-length", 0)) > limit:
        return 413, f"This is too large. The limit is {limit // 1024**2} MB at once."
    return None


def is_cross_site(request: Request) -> bool:
    """Tell whether another website caused this change request (CSRF)."""
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return False
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None:
        return fetch_site not in {"same-origin", "none"}
    # Browsers leave out Sec-Fetch-Site on plain HTTP addresses other than localhost.
    origin = request.headers.get("origin")
    return origin is not None and urlsplit(origin).netloc != request.headers.get("host")
