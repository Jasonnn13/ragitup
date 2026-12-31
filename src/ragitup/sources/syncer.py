import logging
import time
from collections.abc import Callable
from dataclasses import replace

from ragitup.db import Connection, Database, Row
from ragitup.files import FilesUnavailable
from ragitup.jobs.loop import Loop
from ragitup.knowledge import service as knowledge
from ragitup.knowledge import store as documents
from ragitup.knowledge.service import SyncedPage, Tools
from ragitup.retrieval.index import IndexUnavailable
from ragitup.sources import service, store
from ragitup.sources.origin import (
    MAX_FAILURES_IN_A_ROW,
    Listing,
    Origin,
    PageGone,
    SourceError,
    many_failures,
)
from ragitup.sources.store import Changes

logger = logging.getLogger(__name__)

SHOWN_PROBLEMS = 5


class Stopping(Exception):
    """The app is being stopped. The sync runs again on the next start."""


class Syncer(Loop):
    """Copies changed pages from one data source at a time in a background thread."""

    def __init__(self, database: Database, tools: Tools) -> None:
        super().__init__(database, idle_seconds=30)
        self._tools = tools

    def run_next(self, db: Connection) -> bool:
        # Only one sync runs at a time, so none can be running now.
        store.restart_interrupted(db, int(time.time()))
        started = store.start_next(db, int(time.time()))
        if started is None:
            return False
        source, run_id = started
        changes = Changes()
        try:
            with service.open_saved(self._tools, source, self._pause) as origin:
                message = sync(db, self._tools, source, origin, changes, self._pause)
            status = "done"
        except Exception as error:
            if self._stopping.is_set():
                return True
            if store.get_source(db, source["id"]) is None:
                return True  # Someone deleted the source during the sync.
            status = "failed"
            if isinstance(error, (SourceError, IndexUnavailable, FilesUnavailable)):
                message = str(error)
            else:
                logger.exception("Source %s could not be synced", source["id"])
                message = "Something unexpected went wrong. See the app's log."
        store.finish(db, run_id, status, changes, message)
        return True

    def _pause(self, seconds: float) -> None:
        if self._stopping.wait(seconds):
            raise Stopping


def sync(
    db: Connection,
    tools: Tools,
    source: Row,
    origin: Origin,
    changes: Changes,
    pause: Callable[[float], None],
) -> str:
    """Copy new and changed pages, count them in changes, and return a note about problems.

    An exception means that the source could not be read. Nothing is removed in that case.
    """
    listing = origin.list_pages()
    known = {page["external_id"]: page for page in documents.list_pages(db, source["id"])}
    pages, gone = list(listing.pages), []
    for external_id in sorted(known.keys() - {page.id for page in pages}):
        pause(0)
        if page := origin.find(external_id):
            pages.append(page)
        elif listing.complete or listing.others_gone:
            gone.append(known[external_id])

    problems: list[str] = []
    readable = failures = 0
    for page in pages:
        pause(0)
        document = known.get(page.id)
        if document and page.version and page.version == document["version"]:
            readable += 1
            continue
        try:
            content = origin.read(page)
        except PageGone:
            if document:
                gone.append(document)
            continue
        except SourceError as error:
            problems.append(f"{page.url or page.id}: {error}")
            changes.skipped += 1
            failures += 1
            if failures == MAX_FAILURES_IN_A_ROW:
                raise many_failures(problems[-1]) from error
            continue
        readable += 1
        failures = 0
        if content.files:
            listed = {page.id for page in pages}
            files = [file for file in content.files if file.id not in listed]
            room = max(listing.limit - len(pages), 0)
            pages += files[:room]
            if len(files) > room:
                listing = replace(listing, complete=False)
        # Read this page again next time, in case one of its new files cannot be saved now.
        new_files = any(file.id not in known for file in content.files)
        synced = SyncedPage(
            source_id=source["id"],
            external_id=page.id,
            url=page.url,
            version=None if new_files else page.version,
            title=content.title,
            text=content.text,
            data=content.data,
            kind=content.kind,
        )
        process = bool(source["auto_process"])
        base_id = source["knowledge_base_id"]
        if knowledge.save_page(db, tools, base_id, document, synced, process):
            if document:
                changes.changed += 1
            else:
                changes.added += 1
    if not readable:
        raise SourceError(
            problems[0] if problems else "None of the listed pages exists. Nothing was removed."
        )
    if source["remove_deleted"]:
        for document in gone:
            pause(0)
            if full := documents.get_document(db, document["id"]):
                knowledge.delete_documents(db, tools, full["embedding_model"], [full["id"]])
                changes.removed += 1
    return _note(listing, problems)


def _note(listing: Listing, problems: list[str]) -> str:
    lines = []
    if not listing.complete:
        lines.append(
            f"There are more pages than the limit of {listing.limit:,}. The rest was left out."
        )
    lines += problems[:SHOWN_PROBLEMS]
    if len(problems) > SHOWN_PROBLEMS:
        lines.append(f"{len(problems) - SHOWN_PROBLEMS} more pages could not be read.")
    return "\n".join(lines)
