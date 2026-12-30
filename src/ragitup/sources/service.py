import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace

from ragitup.crypto import DecryptError
from ragitup.db import Connection, Row
from ragitup.forms import FormError, valid_name
from ragitup.knowledge import store as knowledge
from ragitup.knowledge.service import Tools, remove_files
from ragitup.sources import store
from ragitup.sources.download import Downloader
from ragitup.sources.kinds import KINDS, Access, SourceForm, default_name
from ragitup.sources.mailbox import Mailbox
from ragitup.sources.origin import Origin, SourceError

INTERVALS = {
    0: "Only on request",
    1: "Every hour",
    6: "Every 6 hours",
    24: "Every day",
    168: "Every week",
}


NEW = SourceForm(page_limit="200", interval_hours="24", auto_process="on", remove_deleted="on")


def form_of(source: Row) -> SourceForm:
    return SourceForm(
        name=source["name"],
        address=source["address"],
        scope=source["scope"],
        account=source["account"],
        page_limit=str(source["page_limit"]),
        interval_hours=str(source["interval_hours"]),
        auto_process="on" if source["auto_process"] else "",
        remove_deleted="on" if source["remove_deleted"] else "",
    )


def try_connection(tools: Tools, form: SourceForm, saved: Row) -> str:
    """Try the settings in the form, and describe what was found."""
    kind = saved["kind"]
    with open_origin(tools, kind, _access(tools, kind, form, saved), _do_not_wait) as origin:
        return origin.test()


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
    name = valid_name(form.name.strip() or default_name(kind, access)[:100])
    now = int(time.time())
    next_sync_at: int | None = now
    unchanged = (
        saved is not None
        and not form.token.strip()
        and (access.address, access.scope, access.page_limit, access.account)
        == (saved["address"], saved["scope"], saved["page_limit"], saved["account"])
    )
    if saved is None or not unchanged:
        with open_origin(tools, kind, access, _do_not_wait) as origin:
            origin.test()
    elif interval != saved["interval_hours"]:
        next_sync_at = now + interval * 3600 if interval else None
    else:
        next_sync_at = saved["next_sync_at"]
    settings: dict[str, object] = {
        "name": name,
        "address": access.address,
        "scope": access.scope,
        "account": access.account,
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


def open_saved(
    tools: Tools, source: Row, pause: Callable[[float], None]
) -> AbstractContextManager[Origin]:
    token = _saved_token(tools, source)
    access = Access(
        source["address"], source["scope"], token, source["page_limit"], source["account"]
    )
    return open_origin(tools, source["kind"], access, pause)


@contextmanager
def open_origin(
    tools: Tools, kind: str, access: Access, pause: Callable[[float], None]
) -> Iterator[Origin]:
    origin = KINDS[kind].open(access, Downloader(tools.http, pause), tools.private_sites)
    try:
        yield origin
    finally:
        if isinstance(origin, Mailbox):
            origin.close()


def _access(tools: Tools, kind: str, form: SourceForm, saved: Row | None) -> Access:
    """Check the form, and take the saved token if there is no new one."""
    about = KINDS[kind]
    access = about.check(form)
    if about.check_token is None:
        return access
    if token := form.token.strip():
        token = about.check_token(token)
    elif saved is not None:
        token = _saved_token(tools, saved)
        # Everyone who can open the knowledge base can change this form. The token must not go
        # to a server of theirs, or show them more than was shared.
        place = (access.address, access.scope, access.account)
        elsewhere = place != (saved["address"], saved["scope"], saved["account"])
        if token and (elsewhere or access.page_limit > saved["page_limit"]):
            raise FormError(f"Enter the {about.asks_for} again to read more or something else.")
    if not token and about.token_required:
        raise FormError(f"Enter the {about.asks_for}.")
    return replace(access, token=token)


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
