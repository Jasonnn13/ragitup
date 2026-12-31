"""Uploaded files and synced pages, in a bucket. Only this module talks to the file storage."""

import logging
import shutil
import tempfile
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO

import boto3
from botocore.config import Config as ClientConfig
from botocore.exceptions import BotoCoreError, ClientError

logger = logging.getLogger(__name__)

# The storage creates it with the first file.
BUCKET = "ragitup"
USER = "ragitup"


class FilesUnavailable(Exception):
    """The file storage did not answer or refused a request. The message is shown on the page."""


@contextmanager
def _reported() -> Iterator[None]:
    try:
        yield
    except BotoCoreError as error:
        raise FilesUnavailable("The file storage is not responding.") from error
    except ClientError as error:
        status = error.response["ResponseMetadata"]["HTTPStatusCode"]
        reason = f"The file storage refused a request (HTTP {status})."
        if status >= 500:
            reason += " The disk of the server may be full."
        raise FilesUnavailable(reason) from error


def _is_missing(error: ClientError) -> bool:
    return bool(error.response["ResponseMetadata"]["HTTPStatusCode"] == 404)


class Files:
    """Keeps one file for each document, named by its ID and never by its original name."""

    def __init__(self, url: str, password: str, prefix: str = "documents/") -> None:
        self._prefix = prefix
        self._client: Any = boto3.client(
            "s3",
            endpoint_url=url,
            aws_access_key_id=USER,
            aws_secret_access_key=password,
            region_name="us-east-1",
            config=ClientConfig(
                connect_timeout=5,
                read_timeout=60,
                retries={"total_max_attempts": 2, "mode": "standard"},
                s3={"addressing_style": "path"},
            ),
        )

    def check(self) -> None:
        """Raise FilesUnavailable if the storage cannot be used right now."""
        with _reported():
            try:
                self._client.head_bucket(Bucket=BUCKET)
            except ClientError as error:
                if not _is_missing(error):
                    raise

    def save(self, document_id: int, content: BinaryIO | bytes) -> None:
        """Save or replace a file in one step, so nobody can read half of it."""
        with _reported():
            self._client.put_object(Bucket=BUCKET, Key=self._key(document_id), Body=content)

    @contextmanager
    def open(self, document_id: int) -> Iterator[Path]:
        """Give a temporary copy on disk. Raise FileNotFoundError if there is no such file."""
        with tempfile.NamedTemporaryFile(delete_on_close=False) as copy:
            with _reported():
                try:
                    found = self._client.get_object(Bucket=BUCKET, Key=self._key(document_id))
                except ClientError as error:
                    if _is_missing(error):
                        raise FileNotFoundError(self._key(document_id)) from error
                    raise
                with found["Body"] as body:
                    shutil.copyfileobj(body, copy)
            copy.close()
            yield Path(copy.name)

    def remove(self, document_ids: Iterable[int]) -> None:
        with _reported():
            for document_id in document_ids:
                self._client.delete_object(Bucket=BUCKET, Key=self._key(document_id))

    def _key(self, document_id: int) -> str:
        return f"{self._prefix}{document_id}"


def copy_folder(files: Files, folder: Path) -> None:
    """Move an installation from before the bucket, where the files were in this folder.

    The folder stays with another name, so this happens only once.
    """
    if not folder.exists():
        return
    # Names with other characters are left over from saving a page that was interrupted.
    for path in [path for path in folder.iterdir() if path.name.isdigit()]:
        with path.open("rb") as content:
            files.save(int(path.name), content)
    kept = folder.rename(folder.with_name(f"files-copied-{int(time.time())}"))
    logger.warning("Copied the files to the file storage. The old folder is now %s", kept)
