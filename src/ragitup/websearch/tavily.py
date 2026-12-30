"""Searches the web with Tavily."""

import re
from dataclasses import dataclass
from typing import Any

import httpx

ADDRESS = "https://api.tavily.com"
# Tavily asks for less than 1,500 characters.
MAX_QUESTION = 1400
PAGES = 5
MAX_TITLE = 200
MAX_TEXT = 3000
MAX_URL = 2000


class WebSearchError(Exception):
    """The web could not be searched. The message is shown to people with an account."""


@dataclass(frozen=True)
class WebPage:
    title: str
    url: str
    # The parts of the page that fit the question.
    text: str


class Tavily:
    def __init__(self, http: httpx.Client, api_key: str) -> None:
        self._http = http
        self._headers = {"Authorization": f"Bearer {api_key}"}

    def check(self) -> None:
        """Raise an error if the key does not work. Costs no credits."""
        self._request("GET", "/usage")

    def search(self, question: str) -> list[WebPage]:
        """Return the best web pages. Costs one credit."""
        body = {"query": question, "search_depth": "basic", "max_results": PAGES}
        try:
            results = self._request("POST", "/search", json=body).json()["results"]
            pages = [_page(result) for result in results[:PAGES]]
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise WebSearchError("Tavily sent an answer that cannot be read.") from error
        return [page for page in pages if page]

    def _request(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = self._http.request(
                method, ADDRESS + path, headers=self._headers, timeout=20, **options
            )
        except httpx.HTTPError as error:
            raise WebSearchError("Tavily could not be reached.") from error
        if response.status_code in {401, 403}:
            raise WebSearchError("Tavily did not accept the API key.")
        if response.status_code == 429:
            raise WebSearchError("Tavily got too many requests. Try again in a few minutes.")
        if response.status_code in {432, 433}:
            raise WebSearchError("The credits of the Tavily account are used up.")
        if not response.is_success:
            raise WebSearchError(f"Tavily answered with an error (HTTP {response.status_code}).")
        return response


def site(url: str) -> str:
    return httpx.URL(url).host


def _page(result: dict[str, Any]) -> WebPage | None:
    """Return a page, or None if its address cannot be a link or it has no text."""
    # Text and title in one line, so that they cannot look like the start of another passage.
    url, text = result["url"], _one_line(result["content"])[:MAX_TEXT]
    if not text or len(url) > MAX_URL or not re.fullmatch(r"https?://[^\s\\]+", _clean(url)):
        return None
    try:
        address = httpx.URL(url)
    except httpx.InvalidURL:
        return None
    # A name before the host would make the link look like it leads to another website.
    if not address.host or address.userinfo:
        return None
    title = _one_line(result.get("title") or "")[:MAX_TITLE]
    return WebPage(title or address.host, url, text)


def _one_line(text: str) -> str:
    return " ".join(_clean(text).split())


def _clean(text: str) -> str:
    """Remove what PostgreSQL cannot save."""
    return text.replace("\0", "").encode(errors="ignore").decode()
