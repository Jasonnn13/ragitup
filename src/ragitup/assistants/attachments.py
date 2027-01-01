"""Reads the files that people attach to a question.

Anyone who can open a published chat can send them. They are therefore read in a program of its
own with little time and memory: python -m ragitup.assistants.attachments <folder>
"""

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Any, BinaryIO

from ragitup.forms import FormError
from ragitup.knowledge import chunking, parsing, pictures
from ragitup.knowledge.layout import safe_variables

logger = logging.getLogger(__name__)

MAX_FILES = 3
MAX_FILE_BYTES = 10 * 1024 * 1024
# For all files of a conversation together. That is about 400 pages.
MAX_CHARACTERS = 1_000_000
# Recognizing the text of scans takes too much time and memory to offer it to everyone.
KINDS = {suffix: kind for suffix, kind in parsing.KINDS.items() if kind != "picture"}
# Only for assistants with a picture model. TIFF files can have many pages.
PICTURES = (".png", ".jpg", ".jpeg", ".webp")
SECONDS = 30
WAIT_SECONDS = 5
MEMORY_BYTES = 1024**3
RULES = chunking.Rules(size=512, overlap=0, delimiters=["\n", "."])

# Each reading keeps one processor busy, and the app needs some for itself.
_places = threading.BoundedSemaphore(2)


@dataclass(frozen=True)
class Upload:
    """A file that someone sent, in whichever place they ask."""

    name: str
    # As its sender states it.
    size: int
    # Only called if the name and size are fine. Raises FormError if there is no content.
    read: Callable[[], BinaryIO]


@dataclass(frozen=True)
class AttachedFile:
    name: str
    passages: list[str]
    # A JPEG file that still has to be described.
    picture: bytes = b""
    # None until it is saved.
    id: int | None = None
    # Only for long files: a vector for each passage, and the embedding model that made them.
    embedding_model: str = ""
    vectors: bytes = b""


def kinds(with_pictures: bool) -> tuple[str, ...]:
    """Return the endings of the files that can be attached."""
    return (*KINDS, *(PICTURES if with_pictures else ()))


def read_files(uploads: Sequence[Upload], with_pictures: bool = False) -> list[AttachedFile]:
    """Return the text of the files, or their picture. Raise FormError if one cannot be used."""
    if not uploads:
        return []
    if len(uploads) > MAX_FILES:
        raise FormError(f"Attach at most {MAX_FILES} files to a question.")
    names = [PurePath(upload.name.replace("\\", "/")).name[-255:] for upload in uploads]
    known = kinds(with_pictures)
    for name, upload in zip(names, uploads, strict=True):
        if PurePath(name).suffix.lower() not in known:
            raise FormError(
                f"{name}: this type of file cannot be read. These can: {', '.join(known)}."
            )
        _check_size(name, upload.size)
    contents = [upload.read() for upload in uploads]
    for name, content in zip(names, contents, strict=True):
        _check_size(name, content.seek(0, 2))
        content.seek(0)
    if not _places.acquire(timeout=WAIT_SECONDS):
        raise FormError("Other files are being read right now. Try again in a minute.")
    try:
        with tempfile.TemporaryDirectory() as folder:
            for number, content in enumerate(contents):
                with (Path(folder) / str(number)).open("wb") as file:
                    shutil.copyfileobj(content, file)
            result = _run(Path(folder), names)
            found = [Path(folder) / f"{number}.jpg" for number in range(len(names))]
            shown = [path.read_bytes() if path.exists() else b"" for path in found]
    finally:
        _places.release()
    if "problem" in result:
        raise FormError(result["problem"])
    return [
        AttachedFile(name, passages, picture)
        for name, passages, picture in zip(names, result["files"], shown, strict=True)
    ]


def _check_size(name: str, size: int) -> None:
    if size > MAX_FILE_BYTES:
        raise FormError(f"{name}: the file is larger than {MAX_FILE_BYTES // 1024**2} MB.")


def check_length(files: Sequence[AttachedFile]) -> None:
    """Raise FormError if the files of a conversation are too long together."""
    if sum(len(passage) for file in files for passage in file.passages) > MAX_CHARACTERS:
        raise FormError(
            f"The files of this conversation have more than {MAX_CHARACTERS:,} characters"
            " together. Attach a shorter file, or start a new conversation."
        )


def _run(folder: Path, names: list[str]) -> dict[str, Any]:
    try:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-m", __name__, str(folder)],
            env=safe_variables(),
            input=json.dumps(names).encode(),
            capture_output=True,
            timeout=SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise FormError("Reading the attached files took too long. Attach shorter ones.") from error
    if done.returncode != 0:
        # Only the kind of error, because its text could contain some of the file.
        reason = done.stderr.decode(errors="replace").strip().rpartition("\n")[2]
        logger.warning(
            "Reading attached files ended with %s: %s", done.returncode, reason.partition(":")[0]
        )
        raise FormError("The attached files could not be read. They may be damaged or too large.")
    result: dict[str, Any] = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    return result


def _read(path: Path, name: str) -> list[str]:
    """Return the passages of a file. A picture has none, and is saved beside the file."""
    if PurePath(name).suffix.lower() in PICTURES:
        try:
            picture = pictures.as_jpeg(pictures.open_picture(path))
        except Exception as error:  # Pillow raises many different types for damaged pictures
            raise parsing.UnreadableFile("This picture is damaged or too large.") from error
        path.with_suffix(".jpg").write_bytes(picture)
        return []
    blocks = parsing.read_blocks(path, KINDS[PurePath(name).suffix.lower()])
    if len(parsing.read_text(blocks)) > MAX_CHARACTERS:
        raise parsing.UnreadableFile(
            f"The file has more than {MAX_CHARACTERS:,} characters, which is too long for a chat."
        )
    return chunking.split_text(blocks, RULES)


def main() -> None:
    folder = Path(sys.argv[1])
    names = json.load(sys.stdin)
    if sys.platform != "win32":
        import resource

        os.nice(10)  # The pages of the app come first.
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    files: list[list[str]] = []
    result: dict[str, Any] = {"files": files}
    for number, name in enumerate(names):
        try:
            files.append(_read(folder / str(number), name))
        except parsing.NoText:
            reason = "No text was found. Text in scanned pages cannot be read here."
            result = {"problem": f"{name}: {reason}"}
            break
        except parsing.UnreadableFile as error:
            result = {"problem": f"{name}: {error}"}
            break
    (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
