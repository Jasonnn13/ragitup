"""Backs up and restores everything the app has saved, except the key that encrypts credentials.

A backup is a zip file:
  tables/<name>    rows in PostgreSQL's own text format
  files/<ID>       uploaded files and the text of synced pages
  vectors/<ID>     for each passage of a knowledge base its entry ID and its vector
  manifest.json    what is inside, with the hashes of the tables
  signature        shows that this installation, or one with the same key, made the file
"""

import json
import logging
import struct
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import IO, Any
from zipfile import BadZipFile, ZipFile

import psycopg
from psycopg.sql import SQL, Identifier

from ragitup.backup.database import BackupError, load_tables, save_tables
from ragitup.crypto import Vault
from ragitup.db import Connection, Row, newest_version, schema_version, single
from ragitup.files import FilesUnavailable
from ragitup.knowledge.service import MAX_FILE_BYTES, Tools, remove_files
from ragitup.retrieval.index import Entry, IndexUnavailable

logger = logging.getLogger(__name__)

_MANIFEST = "manifest.json"
_SIGNATURE = "signature"
_MAX_MANIFEST_BYTES = 1024 * 1024
_ID_BYTES = 16
_CREDENTIALS = (
    ("provider", "api_key_encrypted"),
    ("langfuse", "secret_key_encrypted"),
    ("tavily", "api_key_encrypted"),
    ("source", "token_encrypted"),
    ("discord_bot", "token_encrypted"),
    ("telegram_bot", "token_encrypted"),
)
_BATCH = 128
# Every entry of the search index: the passages and their parts.
_ENTRIES = (
    "(SELECT id AS chunk_id, point_id, document_id, text, enabled, FALSE AS is_part FROM chunk"
    " UNION ALL SELECT chunk_id, chunk_part.point_id, document_id, chunk_part.text, enabled, TRUE"
    " FROM chunk_part JOIN chunk ON chunk.id = chunk_id) AS entry"
)
_BEFORE_UPDATE = "before-update-from-version-"


@dataclass(frozen=True)
class Restored:
    # Passages that search cannot find, because the backup has no vector for them.
    missing: int
    # Saved API keys and tokens were left out.
    locked: bool


def save_backup(db: Connection, tools: Tools, target: Path) -> None:
    # Everything is read as it was at the same moment, and a restore has to wait.
    with ZipFile(target, "w") as archive, db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        manifest = save_tables(db, archive)
        for document in db.execute("SELECT id FROM document ORDER BY id").fetchall():
            try:
                with tools.files.open(document["id"]) as path:
                    archive.write(path, f"files/{document['id']}")
            except FileNotFoundError:
                logger.warning("The file of document %s is missing", document["id"])
        bases = db.execute("SELECT id, embedding_model FROM knowledge_base ORDER BY id").fetchall()
        sizes = {base["id"]: _save_vectors(db, tools, archive, base) for base in bases}
        manifest |= {"app": "ragitup", "complete": True, "vector_sizes": sizes}
        _save_manifest(archive, tools.vault, manifest)


def save_before_update(db: Connection, vault: Vault, folder: Path) -> None:
    """Copy the database if a migration is about to change it. Files and vectors stay as they are.

    A failed update is tried again on each start, so the copy of one version is replaced.
    """
    version = schema_version(db)
    if version == 0 or version >= newest_version():
        return
    folder.mkdir(exist_ok=True)
    unfinished = folder / "unfinished.zip"
    # Only the app may read it, because it holds conversations and the hash of the password.
    unfinished.unlink(missing_ok=True)
    unfinished.touch(mode=0o600, exist_ok=False)
    with ZipFile(unfinished, "w") as archive, db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        manifest = save_tables(db, archive) | {"app": "ragitup", "complete": False}
        _save_manifest(archive, vault, manifest)
    copy = unfinished.replace(folder / f"{_BEFORE_UPDATE}{version}.zip")
    logger.warning("Copied the database to %s before the update", copy)


def list_copies(folder: Path) -> list[Path]:
    """Return the copies made before updates, newest first."""
    copies = folder.glob(f"{_BEFORE_UPDATE}*.zip")
    return sorted(copies, key=lambda path: path.stat().st_mtime, reverse=True)


def restore(db: Connection, tools: Tools, source: IO[bytes]) -> Restored:
    """Replace everything with the content of a backup.

    The database is replaced as a whole or not at all. Files are replaced one by one.
    """
    with _opened(source) as (archive, manifest):
        tools.files.check()
        old_points = _points_by_model(db)
        old_documents = _document_ids(db)
        vectors = 0
        with db.transaction():
            try:
                load_tables(db, archive, manifest)
                # A changed file could send the keys of this installation to another address.
                locked = not _is_signed(archive, tools.vault) and _lock_credentials(db)
            except (psycopg.DatabaseError, KeyError, TypeError, ValueError) as error:
                logger.exception("A backup could not be loaded")
                raise BackupError("This backup is damaged. Nothing was changed.") from error
            if manifest["complete"]:
                try:
                    _load_files(db, tools, archive)
                    vectors = _load_vectors(db, tools, archive, manifest["vector_sizes"])
                except (FilesUnavailable, IndexUnavailable) as error:
                    raise BackupError(
                        f"{error} The restore stopped halfway. Start it again when this works."
                    ) from error
        if not manifest["complete"]:
            return Restored(0, locked)
        _remove_leftovers(db, tools, old_points, old_documents)
        passages = single(db, "SELECT count(*) AS count FROM chunk")["count"]
        return Restored(passages - vectors, locked)


@contextmanager
def _opened(source: IO[bytes]) -> Iterator[tuple[ZipFile, dict[str, Any]]]:
    """Open a backup and read it once completely, before anything is replaced."""
    try:
        archive = ZipFile(source)
        if archive.getinfo(_MANIFEST).file_size > _MAX_MANIFEST_BYTES:
            raise ValueError("The manifest is too large")
        if any(
            entry.filename.startswith("files/") and entry.file_size > MAX_FILE_BYTES
            for entry in archive.infolist()
        ):
            raise ValueError("A file is too large")
        manifest = json.loads(archive.read(_MANIFEST))
        usable = manifest["app"] == "ragitup" and archive.testzip() is None
    except (BadZipFile, KeyError, TypeError, ValueError, EOFError) as error:
        raise BackupError("This is not a backup of RagItUp, or it is incomplete.") from error
    if not usable:
        raise BackupError("This is not a backup of RagItUp, or it is damaged.")
    with archive:
        yield archive, manifest


def _save_manifest(archive: ZipFile, vault: Vault, manifest: dict[str, Any]) -> None:
    archive.writestr(_MANIFEST, json.dumps(manifest))
    archive.writestr(_SIGNATURE, vault.sign(archive.read(_MANIFEST)))


def _is_signed(archive: ZipFile, vault: Vault) -> bool:
    """Tell whether the tables are as an app with this encryption key has saved them."""
    if _SIGNATURE not in archive.namelist():
        return False
    with archive.open(_SIGNATURE) as file:
        signature = file.read(1000)
    return vault.is_signed(archive.read(_MANIFEST), signature)


def _lock_credentials(db: Connection) -> bool:
    """Make all credentials unreadable, so the app asks for them. Return False if there are none."""
    changed = 0
    for table, column in _CREDENTIALS:
        query = SQL("UPDATE {} SET {} = '' WHERE {} IS NOT NULL")
        name = Identifier(column)
        changed += db.execute(query.format(Identifier(table), name, name)).rowcount
    return changed > 0


def _save_vectors(db: Connection, tools: Tools, archive: ZipFile, base: Row) -> int:
    """Write the vectors of a knowledge base. Return how many numbers each one has."""
    rows = db.execute(
        f"SELECT point_id FROM {_ENTRIES} JOIN document ON document.id = document_id"  # noqa: S608
        " WHERE knowledge_base_id = %s ORDER BY chunk_id",
        (base["id"],),
    ).fetchall()
    size = 0
    with archive.open(f"vectors/{base['id']}", "w", force_zip64=True) as file:
        for batch in batched((row["point_id"] for row in rows), _BATCH):
            for point_id, vector in tools.index.vectors(base["embedding_model"], batch).items():
                size = len(vector)
                file.write(uuid.UUID(point_id).bytes + struct.pack(f"<{size}f", *vector))
    return size


def _load_files(db: Connection, tools: Tools, archive: ZipFile) -> None:
    names = set(archive.namelist())
    for document_id in _document_ids(db):
        name = f"files/{document_id}"
        if name not in names:
            continue
        tools.files.save(document_id, archive.read(name))


def _load_vectors(db: Connection, tools: Tools, archive: ZipFile, sizes: dict[str, int]) -> int:
    """Add the vectors to the index with the texts from the database. Return how many passages."""
    added = 0
    for base in db.execute("SELECT id, embedding_model FROM knowledge_base").fetchall():
        # JSON has only text as names.
        size = sizes[str(base["id"])]
        with archive.open(f"vectors/{base['id']}") as file:
            while data := file.read(_BATCH * (_ID_BYTES + 4 * size)):
                batch = _unpacked(data, size)
                rows = db.execute(
                    "SELECT point_id, document_id, text, enabled, is_part"  # noqa: S608
                    f" FROM {_ENTRIES}"
                    " WHERE point_id = ANY(%s)",
                    (list(batch),),
                ).fetchall()
                entries = [
                    Entry(
                        row["point_id"],
                        row["document_id"],
                        row["text"],
                        batch[row["point_id"]],
                        row["is_part"],
                    )
                    for row in rows
                ]
                tools.index.add(base["embedding_model"], base["id"], entries)
                if off := [row["point_id"] for row in rows if not row["enabled"]]:
                    tools.index.set_enabled(base["embedding_model"], off, False)
                added += sum(not row["is_part"] for row in rows)
    return added


def _unpacked(data: bytes, size: int) -> dict[str, list[float]]:
    length = _ID_BYTES + 4 * size
    records = (data[start : start + length] for start in range(0, len(data), length))
    return {
        str(uuid.UUID(bytes=record[:_ID_BYTES])): list(
            struct.unpack(f"<{size}f", record[_ID_BYTES:])
        )
        for record in records
    }


def _remove_leftovers(
    db: Connection, tools: Tools, old_points: dict[str, set[str]], old_documents: set[int]
) -> None:
    """Remove files and search entries that only the replaced data used. Nothing finds them."""
    remove_files(tools, sorted(old_documents - _document_ids(db)))
    points = _points_by_model(db)
    try:
        for model, old in old_points.items():
            for batch in batched(old - points.get(model, set()), 1000):
                tools.index.remove_points(model, list(batch))
    except IndexUnavailable:
        logger.warning("Old search entries could not be removed", exc_info=True)


def _points_by_model(db: Connection) -> dict[str, set[str]]:
    rows = db.execute(
        f"SELECT embedding_model, array_agg(point_id) AS points FROM {_ENTRIES}"  # noqa: S608
        " JOIN document ON document.id = document_id"
        " JOIN knowledge_base ON knowledge_base.id = knowledge_base_id GROUP BY embedding_model"
    )
    return {row["embedding_model"]: set(row["points"]) for row in rows}


def _document_ids(db: Connection) -> set[int]:
    return {row["id"] for row in db.execute("SELECT id FROM document")}


def file_name() -> str:
    return time.strftime("ragitup-backup-%Y-%m-%d.zip")
