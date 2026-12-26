import logging
import shutil
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import BinaryIO

import httpx

from ragitup.crypto import Vault
from ragitup.jobs import store as jobs
from ragitup.jobs.worker import JobFailed
from ragitup.knowledge import chunking, parsing, store
from ragitup.providers import service as providers
from ragitup.providers.openrouter import ProviderError
from ragitup.providers.store import get_default_models
from ragitup.retrieval.index import Entry, Index, IndexUnavailable
from ragitup.retrieval.search import Settings

logger = logging.getLogger(__name__)

MAX_NAME = 100
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_CHUNK_CHARACTERS = 20_000
PARSERS = {"general": "General", "qa": "Questions and answers"}


class KnowledgeError(Exception):
    """A problem the builder can fix. The message is shown on the page."""


@dataclass(frozen=True)
class Tools:
    """What knowledge work needs besides the database."""

    files: Path
    vault: Vault
    http: httpx.Client
    index: Index


def create_knowledge_base(db: sqlite3.Connection, name: str) -> int:
    embedding_model = get_default_models(db).get("embedding")
    if embedding_model is None:
        raise KnowledgeError("Choose the default models first, on the Models page.")
    try:
        return store.add_knowledge_base(db, _valid_name(name), embedding_model)
    except sqlite3.IntegrityError as error:
        raise KnowledgeError("There is already a knowledge base with this name.") from error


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
        raise KnowledgeError("Choose how files are split.")
    ends = delimiters.split()
    if not ends or len(ends) > 20:
        raise KnowledgeError("Enter 1 to 20 places to split at, separated by spaces.")
    settings: dict[str, str | int] = {
        "name": _valid_name(name),
        "parser": parser,
        "chunk_size": whole_number("Passage size", chunk_size, 50, 2048),
        "overlap": whole_number("Overlap", overlap, 0, 50),
        "delimiters": " ".join(ends),
    }
    try:
        store.update_knowledge_base(db, knowledge_base_id, settings)
    except sqlite3.IntegrityError as error:
        raise KnowledgeError("There is already a knowledge base with this name.") from error


def delete_knowledge_base(db: sqlite3.Connection, tools: Tools, base: sqlite3.Row) -> None:
    # Qdrant goes first: if it is down, nothing is deleted and the builder can try again.
    tools.index.remove_knowledge_base(base["embedding_model"], base["id"])
    documents = store.list_documents(db, base["id"])
    store.delete_knowledge_base(db, base["id"])
    for document in documents:
        _file(tools, document["id"]).unlink(missing_ok=True)


def add_file(
    db: sqlite3.Connection, tools: Tools, knowledge_base_id: int, filename: str, content: BinaryIO
) -> None:
    name = PurePath(filename.replace("\\", "/")).name[-255:]
    kind = parsing.KINDS.get(PurePath(name).suffix.lower())
    if kind is None:
        raise KnowledgeError(f"{name}: only PDF, Word (.docx) and text (.txt) files can be added.")
    size = content.seek(0, 2)
    content.seek(0)
    if size > MAX_FILE_BYTES:
        raise KnowledgeError(f"{name}: the file is larger than {MAX_FILE_BYTES // 1024**2} MB.")
    # The transaction ends after the file is saved, so the worker never sees a missing file.
    with db:
        document_id = store.add_document(db, knowledge_base_id, name, kind, size)
        with _file(tools, document_id).open("wb") as target:
            shutil.copyfileobj(content, target)
        jobs.enqueue(db, document_id)


def process_again(db: sqlite3.Connection, document_ids: list[int]) -> None:
    with db:
        for document_id in document_ids:
            jobs.enqueue(db, document_id)


def delete_document(db: sqlite3.Connection, tools: Tools, document: sqlite3.Row) -> None:
    tools.index.remove_document(document["embedding_model"], document["id"])
    store.delete_document(db, document["id"])
    _file(tools, document["id"]).unlink(missing_ok=True)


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


def search_settings(
    threshold: str, keyword_weight: str, candidates: str, top_n: str, rerank_model: str | None
) -> Settings:
    settings = Settings(
        threshold=whole_number("Lowest score", threshold, 0, 100) / 100,
        keyword_weight=whole_number("Keyword weight", keyword_weight, 0, 100) / 100,
        candidates=whole_number("Passages to compare", candidates, 1, 256),
        top_n=whole_number("Passages to return", top_n, 1, 50),
        rerank_model=rerank_model,
    )
    if settings.top_n > settings.candidates:
        raise KnowledgeError("Compare at least as many passages as you return.")
    return settings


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
    router = providers.open_saved(db, tools.vault, tools.http)
    vectors = router.embed(model, texts, "document")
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


def _valid_name(name: str) -> str:
    name = name.strip()
    if not name or len(name) > MAX_NAME:
        raise KnowledgeError(f"Enter a name of 1 to {MAX_NAME} characters.")
    return name


def _valid_chunk(text: str) -> str:
    text = text.replace("\r\n", "\n").strip()
    if not text or len(text) > MAX_CHUNK_CHARACTERS:
        raise KnowledgeError(f"Enter a passage of 1 to {MAX_CHUNK_CHARACTERS:,} characters.")
    return text


def whole_number(label: str, text: str, low: int, high: int) -> int:
    try:
        number = int(text)
    except ValueError:
        number = low - 1
    if not low <= number <= high:
        raise KnowledgeError(f"{label} must be a whole number from {low} to {high}.")
    return number
