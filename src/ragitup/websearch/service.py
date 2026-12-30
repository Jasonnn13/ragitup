import re

import httpx

from ragitup.crypto import DecryptError, Vault, masked
from ragitup.db import Connection
from ragitup.forms import FormError
from ragitup.websearch import store
from ragitup.websearch.tavily import Tavily, WebSearchError


def save(db: Connection, vault: Vault, http: httpx.Client, api_key: str) -> None:
    """Check the key with Tavily, then save it."""
    api_key = api_key.strip()
    if not re.fullmatch(r"[!-~]{1,500}", api_key):
        raise FormError("Enter the API key exactly as Tavily shows it, without spaces.")
    Tavily(http, api_key).check()
    store.save_key(db, vault.encrypt(api_key))


def open_tavily(db: Connection, vault: Vault, http: httpx.Client) -> Tavily:
    return Tavily(http, _key(db, vault))


def masked_key(db: Connection, vault: Vault) -> str:
    """Return the key for display, or nothing if Tavily is not connected."""
    if store.get_key(db) is None:
        return ""
    try:
        return masked(_key(db, vault))
    except WebSearchError:
        return "cannot be read"


def _key(db: Connection, vault: Vault) -> str:
    encrypted = store.get_key(db)
    if encrypted is None:
        raise WebSearchError("Tavily is not connected.")
    try:
        return vault.decrypt(encrypted)
    except DecryptError as error:
        raise WebSearchError(
            "The saved API key of Tavily can no longer be read, because RagItUp's own secret key"
            " has changed. Enter the API key again."
        ) from error
