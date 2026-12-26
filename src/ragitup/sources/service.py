import sqlite3
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from pydantic import BaseModel

from ragitup.crypto import DecryptError
from ragitup.forms import FormError, valid_name
from ragitup.knowledge import store as knowledge
from ragitup.knowledge.service import Tools, remove_files
from ragitup.sources import store
from ragitup.sources.download import Downloader
from ragitup.sources.notion import Notion
from ragitup.sources.origin import MAX_PAGES, Origin, SourceError
from ragitup.sources.sitemap import Sitemap, website

KINDS = {"sitemap": "Website", "notion": "Notion"}
INTERVALS = {
    0: "Only on request",
    1: "Every hour",
    6: "Every 6 hours",
    24: "Every day",
    168: "Every week",
}


class SourceForm(BaseModel):
    name: str = ""
    address: str = ""
    scope: str = ""
    token: str = ""
    interval_hours: str = ""
    auto_process: str = ""
    remove_deleted: str = ""


NEW = SourceForm(interval_hours="24", auto_process="on", remove_deleted="on")


def form_of(source: sqlite3.Row) -> SourceForm:
    return SourceForm(
        name=source["name"],
        address=source["address"],
        scope=source["scope"],
        interval_hours=str(source["interval_hours"]),
        auto_process="on" if source["auto_process"] else "",
        remove_deleted="on" if source["remove_deleted"] else "",
    )


def try_connection(tools: Tools, form: SourceForm, saved: sqlite3.Row) -> str:
    """Try the settings in the form, and describe what was found."""
    kind = saved["kind"]
    address, scope, token = _connection(tools, kind, form, saved)
    return _describe(open_origin(tools, kind, address, scope, token, _do_not_wait))


def save_source(
    db: sqlite3.Connection,
    tools: Tools,
    knowledge_base_id: int,
    kind: str,
    form: SourceForm,
    saved: sqlite3.Row | None = None,
) -> int:
    """Add a source or change a saved one. A new connection must work before it is saved."""
    if form.interval_hours not in {str(hours) for hours in INTERVALS}:
        raise FormError("Choose how often to look for changes.")
    interval = int(form.interval_hours)
    address, scope, token = _connection(tools, kind, form, saved)
    default_name = (urlsplit(address).hostname or "Website") if address else "Notion"
    name = valid_name(form.name.strip() or default_name[:100])
    now = int(time.time())
    next_sync_at: int | None = now
    unchanged = (
        saved is not None
        and not form.token.strip()
        and (address, scope) == (saved["address"], saved["scope"])
    )
    if saved is None or not unchanged:
        _describe(open_origin(tools, kind, address, scope, token, _do_not_wait))
    elif interval != saved["interval_hours"]:
        next_sync_at = now + interval * 3600 if interval else None
    else:
        next_sync_at = saved["next_sync_at"]
    settings: dict[str, object] = {
        "name": name,
        "address": address,
        "scope": scope,
        "token_encrypted": tools.vault.encrypt(token) if token else None,
        "interval_hours": interval,
        "auto_process": bool(form.auto_process),
        "remove_deleted": bool(form.remove_deleted),
        "next_sync_at": next_sync_at,
    }
    if saved is None:
        return store.add_source(db, knowledge_base_id, kind, settings)
    store.update_source(db, saved["id"], settings)
    return int(saved["id"])


def delete_source(db: sqlite3.Connection, tools: Tools, source: sqlite3.Row) -> None:
    # Qdrant goes first: if it is down, nothing is deleted and the builder can try again.
    document_ids = [page["id"] for page in knowledge.list_pages(db, source["id"])]
    tools.index.remove_documents(source["embedding_model"], document_ids)
    remove_files(tools, store.delete_source(db, source["id"]))


def open_saved(tools: Tools, source: sqlite3.Row, pause: Callable[[float], None]) -> Origin:
    token = _saved_token(tools, source)
    return open_origin(tools, source["kind"], source["address"], source["scope"], token, pause)


def open_origin(
    tools: Tools,
    kind: str,
    address: str,
    scope: str,
    token: str,
    pause: Callable[[float], None],
) -> Origin:
    downloader = Downloader(tools.http, pause)
    if kind == "notion":
        return Notion(downloader, token)
    return Sitemap(downloader, address, scope, tools.private_sites)


def _connection(
    tools: Tools, kind: str, form: SourceForm, saved: sqlite3.Row | None
) -> tuple[str, str, str]:
    """Return the checked address, scope and token."""
    if kind == "notion":
        token = form.token.strip()
        if not token and saved is not None:
            token = _saved_token(tools, saved)
        if not token or not token.isascii() or not token.isprintable() or " " in token:
            raise FormError("Enter the API token exactly as Notion shows it.")
        return "", "", token
    address, scope = form.address.strip(), form.scope.strip()
    if website(address) is None or len(address) > 2000:
        raise FormError("Enter the full address of the sitemap, starting with https://.")
    if scope and website(scope) != website(address):
        raise FormError("“Only addresses that begin with” must be on the same website.")
    return address, scope, ""


def _saved_token(tools: Tools, source: sqlite3.Row) -> str:
    if source["token_encrypted"] is None:
        return ""
    try:
        return tools.vault.decrypt(source["token_encrypted"])
    except DecryptError as error:
        raise SourceError(
            "The saved token cannot be read, because the app's secret key changed. Enter it again."
        ) from error


def _describe(origin: Origin) -> str:
    listing = origin.list_pages()
    count = len(listing.pages)
    if not listing.complete:
        return f"It works. There are more than {MAX_PAGES:,} pages, and only that many are read."
    return f"It works. Found {count:,} {'page' if count == 1 else 'pages'}."


def _do_not_wait(seconds: float) -> None:
    raise SourceError("The server is busy. Try again in a few minutes.")
