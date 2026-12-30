import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from pydantic import BaseModel

from ragitup.crypto import DecryptError
from ragitup.db import Connection, Row
from ragitup.forms import FormError, valid_name
from ragitup.knowledge import store as knowledge
from ragitup.knowledge.service import Tools, remove_files
from ragitup.sources import store
from ragitup.sources.download import Downloader
from ragitup.sources.links import Links
from ragitup.sources.notion import Notion
from ragitup.sources.origin import MAX_PAGES, Origin, SourceError
from ragitup.sources.sitemap import Sitemap
from ragitup.sources.website import website

KINDS = {"sitemap": "Website", "links": "Website", "notion": "Notion"}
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
    page_limit: str = ""
    interval_hours: str = ""
    auto_process: str = ""
    remove_deleted: str = ""


@dataclass(frozen=True)
class Access:
    """What it takes to read a source."""

    address: str = ""
    scope: str = ""
    token: str = ""
    page_limit: int = MAX_PAGES


NEW = SourceForm(page_limit="200", interval_hours="24", auto_process="on", remove_deleted="on")


def form_of(source: Row) -> SourceForm:
    return SourceForm(
        name=source["name"],
        address=source["address"],
        scope=source["scope"],
        page_limit=str(source["page_limit"]),
        interval_hours=str(source["interval_hours"]),
        auto_process="on" if source["auto_process"] else "",
        remove_deleted="on" if source["remove_deleted"] else "",
    )


def try_connection(tools: Tools, form: SourceForm, saved: Row) -> str:
    """Try the settings in the form, and describe what was found."""
    kind = saved["kind"]
    return open_origin(tools, kind, _access(tools, kind, form, saved), _do_not_wait).test()


def save_source(
    db: Connection,
    tools: Tools,
    knowledge_base_id: int,
    kind: str,
    form: SourceForm,
    saved: Row | None = None,
) -> int:
    """Add a source or change a saved one. A new connection must work before it is saved."""
    if form.interval_hours not in {str(hours) for hours in INTERVALS}:
        raise FormError("Choose how often to look for changes.")
    interval = int(form.interval_hours)
    access = _access(tools, kind, form, saved)
    default_name = (urlsplit(access.address).hostname or "Website") if access.address else "Notion"
    name = valid_name(form.name.strip() or default_name[:100])
    now = int(time.time())
    next_sync_at: int | None = now
    unchanged = (
        saved is not None
        and not form.token.strip()
        and (access.address, access.scope, access.page_limit)
        == (saved["address"], saved["scope"], saved["page_limit"])
    )
    if saved is None or not unchanged:
        open_origin(tools, kind, access, _do_not_wait).test()
    elif interval != saved["interval_hours"]:
        next_sync_at = now + interval * 3600 if interval else None
    else:
        next_sync_at = saved["next_sync_at"]
    settings: dict[str, object] = {
        "name": name,
        "address": access.address,
        "scope": access.scope,
        "token_encrypted": tools.vault.encrypt(access.token) if access.token else None,
        "page_limit": access.page_limit,
        "interval_hours": interval,
        "auto_process": bool(form.auto_process),
        "remove_deleted": bool(form.remove_deleted),
        "next_sync_at": next_sync_at,
    }
    if saved is None:
        return store.add_source(db, knowledge_base_id, kind, settings)
    store.update_source(db, saved["id"], settings)
    return int(saved["id"])


def delete_source(db: Connection, tools: Tools, source: Row) -> None:
    # The database goes last: if a service is down, the builder can try again.
    tools.files.check()
    document_ids = [page["id"] for page in knowledge.list_pages(db, source["id"])]
    tools.index.remove_documents(source["embedding_model"], document_ids)
    remove_files(tools, store.delete_source(db, source["id"]))


def open_saved(tools: Tools, source: Row, pause: Callable[[float], None]) -> Origin:
    token = _saved_token(tools, source)
    access = Access(source["address"], source["scope"], token, source["page_limit"])
    return open_origin(tools, source["kind"], access, pause)


def open_origin(tools: Tools, kind: str, access: Access, pause: Callable[[float], None]) -> Origin:
    downloader = Downloader(tools.http, pause)
    if kind == "notion":
        return Notion(downloader, access.token)
    address, scope, sites = access.address, access.scope, tools.private_sites
    if kind == "links":
        return Links(downloader, address, scope, access.page_limit, sites)
    return Sitemap(downloader, address, scope, sites)


def _access(tools: Tools, kind: str, form: SourceForm, saved: Row | None) -> Access:
    """Check the parts of the form that this kind of source needs."""
    if kind == "notion":
        token = form.token.strip()
        if not token and saved is not None:
            token = _saved_token(tools, saved)
        if not token or not token.isascii() or not token.isprintable() or " " in token:
            raise FormError("Enter the API token exactly as Notion shows it.")
        return Access(token=token)
    address, scope = form.address.strip(), form.scope.strip()
    if website(address) is None or len(address) > 2000:
        raise FormError("Enter the full address, starting with https://.")
    if scope and website(scope) != website(address):
        raise FormError("“Only addresses that begin with” must be on the same website.")
    if kind == "sitemap":
        return Access(address, scope)
    limit = form.page_limit.strip()
    if not re.fullmatch(r"[0-9]{1,4}", limit) or not 1 <= int(limit) <= MAX_PAGES:
        raise FormError(f"Enter how many pages to read, from 1 to {MAX_PAGES:,}.")
    return Access(address, scope, page_limit=int(limit))


def _saved_token(tools: Tools, source: Row) -> str:
    if source["token_encrypted"] is None:
        return ""
    try:
        return tools.vault.decrypt(source["token_encrypted"])
    except DecryptError as error:
        raise SourceError(
            "The saved token cannot be read, because the app's secret key changed. Enter it again."
        ) from error


def _do_not_wait(seconds: float) -> None:
    raise SourceError("The server is busy. Try again in a few minutes.")
