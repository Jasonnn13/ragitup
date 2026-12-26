"""Fetches pages from other servers, with limits on size, time and repetition."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from ragitup.sources.origin import SourceError

MAX_SECONDS = 60
MAX_TRIES = 4
MAX_PAUSE = 60
BUSY = {429, 503, 529}
# A body can be packed several times, and would then unpack to gigabytes in one step.
ENCODINGS = {"", "identity", "gzip", "deflate"}


@dataclass(frozen=True)
class Reply:
    status: int
    headers: httpx.Headers
    body: bytes


class Downloader:
    def __init__(self, client: httpx.Client, pause: Callable[[float], None]) -> None:
        """pause waits this many seconds. It may raise an exception to give up instead."""
        self._client = client
        self._pause = pause

    def fetch(self, method: str, url: str | httpx.URL, max_bytes: int, **options: Any) -> Reply:
        """Send a request, and repeat it if the server is busy. Redirects are not followed."""
        for _ in range(MAX_TRIES - 1):
            reply = self._fetch_once(method, url, max_bytes, **options)
            if reply.status not in BUSY:
                return reply
            wanted = reply.headers.get("retry-after", "")
            self._pause(min(int(wanted), MAX_PAUSE) if wanted.isdecimal() else 5)
        return self._fetch_once(method, url, max_bytes, **options)

    def _fetch_once(
        self, method: str, url: str | httpx.URL, max_bytes: int, **options: Any
    ) -> Reply:
        deadline = time.monotonic() + MAX_SECONDS
        body = bytearray()
        try:
            with self._client.stream(method, url, **options) as response:
                if response.headers.get("content-encoding", "").lower() not in ENCODINGS:
                    raise SourceError("It is packed in an unusual way.")
                for piece in response.iter_bytes():
                    body += piece
                    if len(body) > max_bytes:
                        raise SourceError(f"It is larger than {max_bytes // 1024**2} MB.")
                    if time.monotonic() > deadline:
                        raise SourceError("It took too long to load.")
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            raise SourceError("The server could not be reached.") from error
        return Reply(response.status_code, response.headers, bytes(body))
