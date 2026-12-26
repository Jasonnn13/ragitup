import hashlib
import logging
import os
import shutil
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import BinaryIO

import httpx

from ragitup.crypto import Vault
from ragitup.forms import FormError, valid_name, whole_number
from ragitup.jobs import store as jobs
from ragitup.jobs.worker import JobFailed
from ragitup.knowledge import chunking, parsing, store
from ragitup.providers import service as providers
from ragitup.providers.client import ProviderError
from ragitup.providers.store import get_default_models
from ragitup.retrieval.index import Entry, Index, IndexUnavailable
from ragitup.tracing.tracer import Tracer

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_CHUNK_CHARACTERS = 20_000
PARSERS = {"general": "General", "qa": "Questions and answers"}


@dataclass(frozen=True)
class Tools:
    """What knowledge work and answers need besides the database."""

    files: Path
    vault: Vault
    http: httpx.Client
    index: Index
    # Host names in a private network from which data sources may read.
    private_sites: tuple[str, ...]
    tracer: Tracer


@dataclass(frozen=True)
class SyncedPage:
    """A page from a data source."""

    source_id: int
    external_id: str
    url: str
    version: str | None
    title: str
    text: str


def create_knowledge_base(db: sqlite3.Connection, name: str, parser: str) -> int:
    if parser not in PARSERS:
        raise FormError("Choose how files are split.")
    embedding_model = get_default_models(db).get("embedding")
    if embedding_model is None:
        raise FormError("Choose the default models first, on the Models page.")
    try:
        return store.add_knowledge_base(db, valid_name(name), embedding_model, parser)
    except sqlite3.IntegrityError as error:
        raise FormError("There is already a knowledge base with this name.") from error


def save_settings(
    db: sqlite3.Connection,
    knowledge_base_id: int,
    name: str,
    parser: str,
    chunk_size: str,
    overlap: str,
    delimiters: str,
) -> None:
    if parser not in PARSERS:
        raise FormError("Choose how files are split.")
    ends = delimiters.split()
    if not ends or len(ends) > 20:
        raise FormError("Enter 1 to 20 places to split at, separated by spaces.")
    settings: dict[str, str | int] = {
        "name": valid_name(name),
        "parser": parser,
        "chunk_size": whole_number("Passage size", chunk_size, 50, 2048),
        "overlap": whole_number("Overlap", overlap, 0, 50),
        "delimiters": " ".join(ends),
    }
    try:
        store.update_knowledge_base(db, knowledge_base_id, settings)
    except sqlite3.IntegrityError as error:
        raise FormError("There is already a knowledge base with this name.") from error


def change_model(db: sqlite3.Connection, tools: Tools, base: sqlite3.Row, model: str) -> None:
    """Use another search model, if there are no passages yet. Then process all files again."""
    providers.open_saved(db, tools.vault, tools.http).require("embedding", model)
    if not store.change_model(db, base["id"], model):
        raise FormError("The search model can change only while there are no passages.")
    process_again(db, store.list_document_ids(db, base["id"]))


def delete_knowledge_base(db: sqlite3.Connection, tools: Tools, base: sqlite3.Row) -> None:
    # Qdrant goes first: if it is down, nothing is deleted and the builder can try again.
    tools.index.remove_knowledge_base(base["embedding_model"], base["id"])
    document_ids = store.list_document_ids(db, base["id"])
    store.delete_knowledge_base(db, base["id"])
    remove_files(tools, document_ids)


def add_file(
    db: sqlite3.Connection, tools: Tools, knowledge_base_id: int, filename: str, content: BinaryIO
) -> None:
    name = PurePath(filename.replace("\\", "/")).name[-255:]
    kind = parsing.KINDS.get(PurePath(name).suffix.lower())
    if kind is None:
        raise FormError(
            f"{name}: only PDF, Word (.docx), text (.txt), Markdown (.md) and CSV files"
            " can be added."
        )
    size = content.seek(0, 2)
    content.seek(0)
    if size > MAX_FILE_BYTES:
        raise FormError(f"{name}: the file is larger than {MAX_FILE_BYTES // 1024**2} MB.")
    # The transaction ends after the file is saved, so the worker never sees a missing file.
    with db:
        document_id = store.add_document(db, knowledge_base_id, name, kind, size)
        with _file(tools, document_id).open("wb") as target:
            shutil.copyfileobj(content, target)
        jobs.enqueue(db, document_id)


def save_page(
    db: sqlite3.Connection,
    tools: Tools,
    knowledge_base_id: int,
    known: sqlite3.Row | None,
    page: SyncedPage,
    process: bool,
) -> bool:
    """Save a page from a data source. Return False if its text is the same as before."""
    # Broken characters, which neither the database nor a file accepts, become question marks.
    title, body = (
        text.encode(errors="replace").decode().replace("\0", "") for text in (page.title, page.text)
    )
    data = f"{title}\n\n{body}".encode()
    details = {
        "source_id": page.source_id,
        "external_id": page.external_id,
        "name": title[:255],
        "size": len(data),
        "url": page.url,
        "content_hash": hashlib.sha256(data).hexdigest(),
        "version": page.version,
    }
    with db:
        if known is None:
            document_id = store.add_page(db, knowledge_base_id, details)
        else:
            document_id = known["id"]
            if not store.update_page(db, document_id, details):
                return False
            if known["content_hash"] == details["content_hash"]:
                return False
        # The worker may be reading the old text, so the file is replaced in one step.
        new = tools.files / f"{document_id}.new"
        new.write_bytes(data)
        os.replace(new, _file(tools, document_id))
        if process:
            jobs.enqueue(db, document_id)
        else:
            store.mark_outdated(db, document_id)
    return True


def process_again(db: sqlite3.Connection, document_ids: list[int]) -> None:
    with db:
        for document_id in document_ids:
            jobs.enqueue(db, document_id)


def delete_document(db: sqlite3.Connection, tools: Tools, document: sqlite3.Row) -> None:
    tools.index.remove_document(document["embedding_model"], document["id"])
    store.delete_document(db, document["id"])
    remove_files(tools, [document["id"]])


def remove_files(tools: Tools, document_ids: list[int]) -> None:
    for document_id in document_ids:
        _file(tools, document_id).unlink(missing_ok=True)


def process_document(db: sqlite3.Connection, tools: Tools, document_id: int) -> None:
    """Read, split, embed and index a document. Raise JobFailed with the reason if it fails."""
    document = store.get_document(db, document_id)
    if document is None:
        return
    store.set_status(db, document_id, "processing")
    model = document["embedding_model"]
    try:
        text = parsing.read_text(_file(tools, document_id), document["kind"])
        entries = _entries(db, tools, model, document_id, _split(document, text))
        tools.index.add(model, document["knowledge_base_id"], entries)
        chunks = [(entry.point_id, entry.text) for entry in entries]
        saved = store.replace_chunks(db, document_id, chunks)
    except parsing.UnreadableFile as error:
        raise JobFailed(str(error), temporary=False) from error
    except ProviderError as error:
        raise JobFailed(str(error), error.temporary) from error
    except IndexUnavailable as error:
        raise JobFailed(str(error), temporary=True) from error
    keep = [entry.point_id for entry in entries] if saved else []
    _clean_up(lambda: tools.index.remove_document(model, document_id, keep))


def add_chunk(db: sqlite3.Connection, tools: Tools, document: sqlite3.Row, text: str) -> None:
    model = document["embedding_model"]
    [entry] = _entries(db, tools, model, document["id"], [_valid_chunk(text)])
    tools.index.add(model, document["knowledge_base_id"], [entry])
    store.add_chunk(db, document["id"], entry.point_id, entry.text)


def edit_chunk(db: sqlite3.Connection, tools: Tools, chunk: sqlite3.Row, text: str) -> None:
    model = chunk["embedding_model"]
    [entry] = _entries(db, tools, model, chunk["document_id"], [_valid_chunk(text)])
    tools.index.add(model, chunk["knowledge_base_id"], [entry])
    if not chunk["enabled"]:
        tools.index.set_enabled(model, entry.point_id, False)
    store.update_chunk_text(db, chunk["id"], entry.point_id, entry.text)
    _clean_up(lambda: tools.index.remove_points(model, [chunk["point_id"]]))


def set_chunk_enabled(
    db: sqlite3.Connection, tools: Tools, chunk: sqlite3.Row, enabled: bool
) -> None:
    tools.index.set_enabled(chunk["embedding_model"], chunk["point_id"], enabled)
    store.set_chunk_enabled(db, chunk["id"], enabled)


def delete_chunk(db: sqlite3.Connection, tools: Tools, chunk: sqlite3.Row) -> None:
    tools.index.remove_points(chunk["embedding_model"], [chunk["point_id"]])
    store.delete_chunk(db, chunk["id"])


def _split(document: sqlite3.Row, text: str) -> list[str]:
    if document["parser"] == "qa":
        chunks = chunking.split_questions(text)
        if not chunks:
            raise parsing.UnreadableFile(
                "No questions were found. Write them as “Q: ...” and “A: ...”, or use a table"
                " with two columns."
            )
        return chunks
    delimiters = [end.replace("\\n", "\n") for end in document["delimiters"].split()]
    return chunking.split_general(text, document["chunk_size"], document["overlap"], delimiters)


def _entries(
    db: sqlite3.Connection, tools: Tools, model: str, document_id: int, texts: list[str]
) -> list[Entry]:
    models = providers.open_saved(db, tools.vault, tools.http)
    vectors = models.embed(model, texts, "document")
    return [
        Entry(str(uuid.uuid4()), document_id, text, vector)
        for text, vector in zip(texts, vectors, strict=True)
    ]


def _clean_up(remove: Callable[[], None]) -> None:
    """Remove outdated entries. Search ignores them, so a failure here is not a problem."""
    try:
        remove()
    except IndexUnavailable:
        logger.warning("Outdated search entries could not be removed", exc_info=True)


def _file(tools: Tools, document_id: int) -> Path:
    return tools.files / str(document_id)


def _valid_chunk(text: str) -> str:
    text = text.replace("\r\n", "\n").strip()
    if not text or len(text) > MAX_CHUNK_CHARACTERS:
        raise FormError(f"Enter a passage of 1 to {MAX_CHUNK_CHARACTERS:,} characters.")
    return text
