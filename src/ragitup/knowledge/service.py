import hashlib
import logging
import math
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from itertools import islice
from pathlib import Path, PurePath
from typing import BinaryIO

import httpx
from psycopg.errors import UniqueViolation

from ragitup.crypto import Vault
from ragitup.db import Connection, Row
from ragitup.files import Files, FilesUnavailable
from ragitup.forms import (
    ChangedMeanwhile,
    FormError,
    is_taken,
    valid_languages,
    valid_name,
    valid_text,
    whole_number,
)
from ragitup.jobs import store as jobs
from ragitup.jobs.worker import JobFailed
from ragitup.knowledge import (
    chunking,
    cleaning,
    columns,
    describing,
    enriching,
    headings,
    label_store,
    labelling,
    parsing,
    store,
)
from ragitup.knowledge.store import Extras
from ragitup.providers import service as providers
from ragitup.providers.client import ProviderError
from ragitup.providers.models import Models
from ragitup.providers.store import get_default_models
from ragitup.retrieval.index import Entry, Index, IndexUnavailable, ModelChanged
from ragitup.sharing import is_owner
from ragitup.tracing.tracer import Tracer

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_FILE_NAME = 255
MAX_CHUNK_CHARACTERS = 20_000
NAME_TAKEN = "There is already a knowledge base with this name."
PARSERS = {
    "general": "General",
    "qa": "Questions and answers",
    "manual": "Manual or guide, by section",
    "paper": "Paper or report, by section",
    "book": "Book, by chapter",
    "laws": "Laws and contracts, by article",
    "table": "Table, one passage for each row",
    "slides": "Slides, one passage for each page",
    "whole": "Whole file as one passage",
}
PDF_READERS = {"thorough": "Thorough", "fast": "Fast"}


@dataclass(frozen=True)
class Tools:
    """What knowledge work and answers need besides the database."""

    files: Files
    vault: Vault
    http: httpx.Client
    index: Index
    # Host names in a private network from which data sources may read.
    private_sites: tuple[str, ...]
    tracer: Tracer


@dataclass(frozen=True)
class SyncedPage:
    """A page or file from a data source."""

    source_id: int
    external_id: str
    url: str
    version: str | None
    title: str
    text: str
    # The content of a file, which is used instead of the text.
    data: bytes | None = None
    kind: str = "txt"


@dataclass(frozen=True)
class Passages:
    """What a file is split into."""

    texts: list[str]
    # What is missing or was done in another way than chosen.
    note: str | None = None
    # The labels of the first passages, if each is a row of a table.
    labels: list[dict[int, str]] = field(default_factory=list)
    # The names of the columns of all tables, if each row is a passage.
    columns: list[str] = field(default_factory=list)


def create_knowledge_base(
    db: Connection, account: Row, name: str, parser: str, sharing: str
) -> int:
    if parser not in PARSERS:
        raise FormError("Choose how files are split.")
    embedding_model = get_default_models(db).get("embedding")
    if embedding_model is None:
        raise FormError("Choose the default models first, on the Models page.")
    name = valid_name(name)
    if is_taken(name, store.list_knowledge_bases(db, account["id"])):
        raise FormError(NAME_TAKEN)
    # Each article of a law stands on its own. Short sections of other texts belong together.
    combine = parser != "laws"
    try:
        return store.add_knowledge_base(
            db, account["id"], name, embedding_model, parser, combine, sharing == "public"
        )
    except UniqueViolation as error:  # Someone else added it a moment ago.
        raise FormError(NAME_TAKEN) from error


def save_settings(
    db: Connection,
    account: Row,
    base: Row,
    version: str,
    name: str,
    sharing: str,
    avatar: str,
    description: str,
    language: str,
    parser: str,
    chunk_size: str,
    overlap: str,
    delimiters: str,
    pdf_reader: str,
    read_scans: str,
    heading_level: str,
    combine_sections: str,
    skip_page_edges: str,
    skip_contents: str,
    tables_apart: str,
    table_context: str,
    part_size: str,
    name_weight: str,
    priority: str,
    write_keywords: str,
    write_questions: str,
    write_summary: str,
    picture_limit: str,
    picture_prompt: str,
) -> None:
    if parser not in PARSERS:
        raise FormError("Choose how files are split.")
    if pdf_reader not in PDF_READERS:
        raise FormError("Choose how PDFs are read.")
    ends = delimiters.split()
    if not ends or len(ends) > 20:
        raise FormError("Enter 1 to 20 places to split at, separated by spaces.")
    small = whole_number("Small passages", part_size, 0, 1024)
    if 0 < small < 20:  # Else one large file becomes millions of texts for the embedding model.
        raise FormError("Small passages need at least 20 tokens. Enter 0 to turn them off.")
    name = valid_name(name)
    visible = store.list_knowledge_bases(db, account["id"])
    if name != base["name"] and is_taken(name, visible, base["id"]):
        raise FormError(NAME_TAKEN)
    settings: dict[str, str | int | None] = {
        "name": name,
        # None keeps what the owner chose, also if it changed just now.
        "is_public": sharing == "public" if is_owner(base, account) else None,
        "avatar": valid_text("Picture", avatar, 16),
        "description": valid_text("Description", description, 500),
        "language": valid_languages(language, 1),
        "parser": parser,
        "chunk_size": whole_number("Passage size", chunk_size, 50, 2048),
        "overlap": whole_number("Overlap", overlap, 0, 50),
        "delimiters": " ".join(ends),
        "pdf_reader": pdf_reader,
        "read_scans": bool(read_scans),
        "heading_level": whole_number("Lowest heading", heading_level, 0, 6),
        "combine_sections": bool(combine_sections),
        "skip_page_edges": bool(skip_page_edges),
        "skip_contents": bool(skip_contents),
        "tables_apart": bool(tables_apart),
        "table_context": whole_number("Text around tables", table_context, 0, 500),
        "part_size": small,
        "name_weight": whole_number("File name weight", name_weight, 0, 50),
        "priority": whole_number("Priority", priority, 0, 100),
        "write_keywords": whole_number("Keywords for each passage", write_keywords, 0, 20),
        "write_questions": whole_number("Questions for each passage", write_questions, 0, 10),
        "write_summary": bool(write_summary),
        "picture_limit": whole_number(
            "Pictures for each file", picture_limit, 0, describing.MAX_PICTURES
        ),
        "picture_prompt": valid_text(
            "Instructions for pictures", picture_prompt, describing.MAX_PROMPT
        ),
    }
    try:
        saved = store.update_knowledge_base(db, base["id"], settings, version)
    except UniqueViolation as error:  # It was taken a moment ago, or is public elsewhere.
        raise FormError(NAME_TAKEN) from error
    if not saved:
        raise ChangedMeanwhile


def change_model(db: Connection, tools: Tools, base: Row, model: str) -> None:
    """Use another embedding model, if there are no passages yet. Then process all files again."""
    providers.open_saved(db, tools.vault, tools.http).require("embedding", model)
    if not store.change_model(db, base["id"], model):
        raise FormError("The embedding model can change only while there are no passages.")
    process_again(db, store.list_document_ids(db, base["id"]))


def delete_knowledge_base(db: Connection, tools: Tools, base: Row) -> None:
    # The database goes last: if a service is down, the builder can try again.
    tools.files.check()
    tools.index.remove_knowledge_base(base["embedding_model"], base["id"])
    document_ids = store.list_document_ids(db, base["id"])
    store.delete_knowledge_base(db, base["id"])
    remove_files(tools, document_ids)


def add_file(
    db: Connection, tools: Tools, knowledge_base_id: int, filename: str, content: BinaryIO
) -> int:
    """Save an uploaded file, to be processed soon. Return its ID."""
    name = PurePath(filename.replace("\\", "/")).name[-MAX_FILE_NAME:]
    kind = parsing.KINDS.get(PurePath(name).suffix.lower())
    if kind is None:
        raise FormError(
            f"{name}: this type of file cannot be added. These can: {', '.join(parsing.KINDS)}."
        )
    size = content.seek(0, 2)
    content.seek(0)
    if size > MAX_FILE_BYTES:
        raise FormError(f"{name}: the file is larger than {MAX_FILE_BYTES // 1024**2} MB.")
    # The transaction ends after the file is saved, so the worker never sees a missing file.
    with db.transaction():
        document_id = store.add_document(db, knowledge_base_id, name, kind, size)
        tools.files.save(document_id, content)
        jobs.enqueue(db, document_id)
    return document_id


def save_page(
    db: Connection,
    tools: Tools,
    knowledge_base_id: int,
    known: Row | None,
    page: SyncedPage,
    process: bool,
) -> bool:
    """Save a page from a data source. Return False if its text is the same as before."""
    # Broken characters, which neither the database nor a file accepts, become question marks.
    title, body = (
        text.encode(errors="replace").decode().replace("\0", "") for text in (page.title, page.text)
    )
    data = f"{title}\n\n{body}".encode() if page.data is None else page.data
    details = {
        "source_id": page.source_id,
        "external_id": page.external_id,
        "name": title[:MAX_FILE_NAME],
        "kind": page.kind,
        "size": len(data),
        "url": page.url,
        "content_hash": hashlib.sha256(data).hexdigest(),
        "version": page.version,
    }
    with db.transaction():
        if known is None:
            document_id = store.add_page(db, knowledge_base_id, details)
        else:
            document_id = known["id"]
            if not store.update_page(db, document_id, details):
                return False
            if known["content_hash"] == details["content_hash"]:
                return False
        tools.files.save(document_id, data)
        if process:
            jobs.enqueue(db, document_id)
        else:
            store.mark_outdated(db, document_id)
    return True


def process_again(db: Connection, document_ids: list[int]) -> None:
    with db.transaction():
        for document_id in store.lock_documents(db, document_ids):
            jobs.enqueue(db, document_id)


def choose_pages(db: Connection, document: Row, pages: str) -> None:
    """Read only some pages of a PDF, and process it again."""
    if document["kind"] != "pdf":
        raise FormError("Pages can be chosen only for PDFs.")
    pages = pages.strip()
    try:
        too_many = pages and len(parsing.page_ranges(pages)) > 50
    except ValueError:
        too_many = True
    if too_many:
        raise FormError("Enter pages like 1-10, 15. Leave it empty to read all of them.")
    with db.transaction():
        store.set_pages(db, document["id"], pages)
        jobs.enqueue(db, document["id"])


def rename_document(db: Connection, document: Row, name: str) -> None:
    """Rename an uploaded file. It keeps its ending, which tells what type of file it is."""
    if document["source_id"]:
        raise FormError("This name comes from the data source. Change it there.")
    name, ending = " ".join(name.split()), PurePath(document["name"]).suffix
    if not name.lower().endswith(ending.lower()):
        name += ending
    if name.lower() == ending.lower() or len(name) > MAX_FILE_NAME:
        raise FormError(f"Enter a name of 1 to {MAX_FILE_NAME} characters.")
    store.rename_document(db, document["id"], name)


def download_name(document: Row) -> str:
    """Return a name with an ending that fits the file. Pages of data sources have none."""
    name: str = document["name"]
    kind: str = document["kind"]
    if parsing.KINDS.get(PurePath(name).suffix.lower()) == kind:
        return name
    return name + next(ending for ending, one in parsing.KINDS.items() if one == kind)


def delete_documents(db: Connection, tools: Tools, model: str, document_ids: list[int]) -> None:
    """Delete documents of one knowledge base, which uses this embedding model."""
    tools.files.check()
    tools.index.remove_documents(model, document_ids)
    store.delete_documents(db, document_ids)
    remove_files(tools, document_ids)


def remove_files(tools: Tools, document_ids: list[int]) -> None:
    """Remove the files of deleted documents. Nothing uses them, so a failure is only logged."""
    try:
        tools.files.remove(document_ids)
    except FilesUnavailable:
        logger.warning(
            "Files of deleted documents were not removed: %s", document_ids, exc_info=True
        )


def process_document(db: Connection, tools: Tools, document_id: int) -> None:
    """Read, split, embed and index a document. Raise JobFailed with the reason if it fails."""
    document = store.get_document(db, document_id)
    if document is None:
        return
    store.set_status(db, document_id, "processing")
    model = document["embedding_model"]

    def open_models() -> Models:
        return providers.open_saved(db, tools.vault, tools.http)

    try:
        with tools.files.open(document_id) as path:
            found, start = _read(db, open_models, document, path)
        extras, missing = enriching.write_extras(db, open_models, document, found.texts)
        chunks, entries = _embedded(db, tools, document, document_id, found.texts, extras)
        for n, values in enumerate(found.labels):
            chunks[n] = replace(chunks[n], labels=values)
        # Later than the embedding model, whose problems would repeat this request.
        unlabelled = labelling.write_labels(db, open_models, document, start)
        note = " ".join(filter(None, (found.note, missing, unlabelled))) or None
        tools.index.add(model, document["knowledge_base_id"], entries)
        saved = store.replace_chunks(db, document_id, chunks, note, found.columns)
    except parsing.UnreadableFile as error:
        raise JobFailed(str(error), temporary=False) from error
    except ProviderError as error:
        raise JobFailed(str(error), error.temporary) from error
    except FileNotFoundError as error:
        message = "The saved file is missing. Delete it here and add it again."
        raise JobFailed(message, temporary=False) from error
    except (IndexUnavailable, FilesUnavailable) as error:
        raise JobFailed(str(error), temporary=not isinstance(error, ModelChanged)) from error
    keep = [entry.point_id for entry in entries] if saved else []
    _clean_up(lambda: tools.index.remove_document(model, document_id, keep))


def _read(
    db: Connection, open_models: Callable[[], Models], document: Row, path: Path
) -> tuple[Passages, str]:
    """Return the passages of a file, and the start of its text."""
    thorough = document["pdf_reader"] == "thorough"
    places: list[parsing.Place] = []
    nothing = None
    try:
        blocks = parsing.read_blocks(
            path, document["kind"], thorough, document["pages"], document["read_scans"], places
        )
    except parsing.NoText as error:
        # A description of its pictures is enough.
        blocks, nothing = [], error
    # The thorough reader leaves out headers and footers itself.
    if document["skip_page_edges"] and document["kind"] == "pdf" and not thorough:
        blocks = cleaning.without_page_edges(blocks)
    if document["skip_contents"]:
        blocks = cleaning.without_contents(blocks)
    labels = label_store.list_labels(db, document["knowledge_base_id"])
    found = _split(document, blocks, labels) if blocks else Passages([])
    described, missing = describing.describe_pictures(db, open_models, document, path, places)
    if nothing and not described:
        raise parsing.NoText(" ".join(filter(None, (str(nothing), missing))))
    # No block is empty, so these have enough text.
    start = parsing.read_text(blocks[: labelling.MAX_TEXT]) or "\n\n".join(described)
    note = " ".join(filter(None, (found.note, missing))) or None
    return replace(found, texts=found.texts + described, note=note), start


def add_chunk(db: Connection, tools: Tools, document: Row, text: str) -> None:
    model = document["embedding_model"]
    [new], entries = _embedded(
        db, tools, document, document["id"], [_valid_chunk(text)], [Extras()]
    )
    tools.index.add(model, document["knowledge_base_id"], entries)
    store.add_chunk(db, document["id"], new)


def edit_chunk(
    db: Connection, tools: Tools, chunk: Row, text: str, extras: Extras, labels: dict[int, str]
) -> None:
    """Save a passage. Only the labels that it has can change."""
    model = chunk["embedding_model"]
    texts, extras = [_valid_chunk(text)], _valid_extras(extras)
    [new], entries = _embedded(db, tools, chunk, chunk["document_id"], texts, [extras])
    tools.index.add(model, chunk["knowledge_base_id"], entries)
    if not chunk["enabled"]:
        tools.index.set_enabled(model, [entry.point_id for entry in entries], False)
    kept = {int(label_id): value for label_id, value in chunk["labels"].items()}
    kept |= {label_id: value for label_id, value in labels.items() if label_id in kept}
    store.update_chunk_text(db, chunk["id"], replace(new, labels=kept))
    _clean_up(lambda: tools.index.remove_points(model, _points(chunk)))


def set_chunk_enabled(db: Connection, tools: Tools, chunk: Row, enabled: bool) -> None:
    tools.index.set_enabled(chunk["embedding_model"], _points(chunk), enabled)
    store.set_chunk_enabled(db, chunk["id"], enabled)


def delete_chunk(db: Connection, tools: Tools, chunk: Row) -> None:
    tools.index.remove_points(chunk["embedding_model"], _points(chunk))
    store.delete_chunk(db, chunk["id"])


def _points(chunk: Row) -> list[str]:
    return [chunk["point_id"], *chunk["parts"]]


def _split(document: Row, blocks: list[parsing.Block], labels: list[Row]) -> Passages:
    parser = document["parser"]
    delimiters = chunking.read_delimiters(document["delimiters"])
    rules = chunking.Rules(
        document["chunk_size"],
        document["overlap"],
        delimiters,
        document["tables_apart"],
        document["table_context"],
    )
    note = None
    if parser == "qa":
        chunks = chunking.split_questions(parsing.read_text(blocks))
        if not chunks:
            raise parsing.UnreadableFile(
                "No questions were found. Write them as “Q: ...” and “A: ...”, or use a table"
                " with two columns."
            )
        return Passages(chunks)
    if parser == "slides":
        if not blocks[0].page:
            raise parsing.UnreadableFile(
                "Only PDF and PowerPoint files have pages. Choose another way to split this file."
            )
        return Passages(_limited(chunking.split_pages(blocks)))
    if parser == "whole":
        text = parsing.read_text(blocks).strip()
        if len(text) > MAX_CHUNK_CHARACTERS:
            raise parsing.UnreadableFile(
                f"This file has more than {MAX_CHUNK_CHARACTERS:,} characters, which is too long"
                " for one passage. Choose another way to split it."
            )
        return Passages([text])
    if parser == "table":
        if split := columns.split_table(blocks, rules, labels):
            rows, note = split
            parts = [(part, values) for text, values in rows for part in _limited([text])]
            return Passages(
                [part for part, _ in parts],
                note,
                [values for _, values in parts],
                columns.column_names(blocks),
            )
        note = "No table was found, so this file was split like General."
    if parser in headings.KINDS:
        level, combine = document["heading_level"], document["combine_sections"]
        found = headings.split_by_heading(blocks, parser, level, combine, rules)
        if found:
            return Passages(found)
        note = "No headings were found, so this file was split like General."
    return Passages(chunking.split_text(blocks, rules), note)


def _limited(texts: list[str]) -> list[str]:
    """Split only passages that would be too long to edit."""
    return [
        text[start : start + MAX_CHUNK_CHARACTERS]
        for text in texts
        for start in range(0, len(text), MAX_CHUNK_CHARACTERS)
    ]


def _embedded(
    db: Connection,
    tools: Tools,
    settings: Row,
    document_id: int,
    texts: list[str],
    extras: list[Extras],
) -> tuple[list[store.NewChunk], list[Entry]]:
    """Embed passages and their parts. The settings also have the name and kind of the file.

    What was written for a passage is searched like a part of it.
    """
    parts = [
        [
            *chunking.split_small(text, settings["part_size"], settings["delimiters"]),
            *filter(None, (extra.keywords, *extra.questions.splitlines(), extra.summary)),
        ]
        for text, extra in zip(texts, extras, strict=True)
    ]
    every = [*texts, *(part for of_one in parts for part in of_one)]
    vectors = _vectors(db, tools, settings, every)
    entries = [
        Entry(str(uuid.uuid4()), document_id, text, vector, is_part=n >= len(texts))
        for n, (text, vector) in enumerate(zip(every, vectors, strict=True))
    ]
    small = iter(entries[len(texts) :])
    chunks = [
        store.NewChunk(
            whole.point_id,
            whole.text,
            [(entry.point_id, entry.text) for entry in islice(small, len(of_one))],
            extra,
        )
        for whole, of_one, extra in zip(entries, parts, extras, strict=False)
    ]
    return chunks, entries


def _vectors(db: Connection, tools: Tools, settings: Row, texts: list[str]) -> list[list[float]]:
    models = providers.open_saved(db, tools.vault, tools.http)
    model, weight = settings["embedding_model"], settings["name_weight"] / 100
    name = _readable_name(settings["name"], settings["kind"])
    if not weight or not name or not texts:
        return models.embed(model, texts, "document")
    about, *vectors = models.embed(model, [name, *texts], "document")
    return [_mixed(about, vector, weight) for vector in vectors]


def _readable_name(name: str, kind: str) -> str:
    """Return "Travel policy" for "Travel_policy.pdf"."""
    return " ".join(re.sub(rf"\.{kind}$", "", name, flags=re.IGNORECASE).replace("_", " ").split())


def _mixed(name: list[float], text: list[float], weight: float) -> list[float]:
    # Without this, a model whose vectors differ in length would change the weight.
    name_part = weight / (math.hypot(*name) or 1)
    text_part = (1 - weight) / (math.hypot(*text) or 1)
    return [name_part * a + text_part * b for a, b in zip(name, text, strict=True)]


def _clean_up(remove: Callable[[], None]) -> None:
    """Remove outdated entries. Search ignores them, so a failure here is not a problem."""
    try:
        remove()
    except IndexUnavailable:
        logger.warning("Outdated search entries could not be removed", exc_info=True)


def _valid_extras(extras: Extras) -> Extras:
    keywords, summary = (" ".join(text.split()) for text in (extras.keywords, extras.summary))
    questions = [" ".join(line.split()) for line in extras.questions.splitlines() if line.strip()]
    if len(keywords) > enriching.MAX_KEYWORDS or len(summary) > enriching.MAX_SUMMARY:
        raise FormError(
            f"Keywords can have at most {enriching.MAX_KEYWORDS:,} characters,"
            f" and a summary {enriching.MAX_SUMMARY:,}."
        )
    if len(questions) > 10 or any(len(text) > enriching.MAX_QUESTION for text in questions):
        raise FormError(
            f"Enter up to 10 questions of at most {enriching.MAX_QUESTION} characters,"
            " each on its own line."
        )
    return Extras(keywords, "\n".join(questions), summary)


def _valid_chunk(text: str) -> str:
    text = text.replace("\r\n", "\n").strip()
    if not text or len(text) > MAX_CHUNK_CHARACTERS:
        raise FormError(f"Enter a passage of 1 to {MAX_CHUNK_CHARACTERS:,} characters.")
    return text
