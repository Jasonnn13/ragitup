import logging
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from ragitup.jobs import store
from ragitup.jobs.loop import Loop

logger = logging.getLogger(__name__)

# How many seconds to wait after each failed attempt before trying again.
RETRY_DELAYS = (5, 15, 60, 300)


class JobFailed(Exception):
    """The work cannot be done. A temporary failure is tried again."""

    def __init__(self, message: str, temporary: bool) -> None:
        super().__init__(message)
        self.temporary = temporary


class Worker(Loop):
    """Processes one document at a time in a background thread."""

    def __init__(
        self,
        database: Path,
        process: Callable[[sqlite3.Connection, int], None],
        report: Callable[[sqlite3.Connection, int, str, str], None],
    ) -> None:
        """report receives the document ID, its new status and a message."""
        super().__init__(database, idle_seconds=2)
        self._process = process
        self._report = report

    def run_next(self, db: sqlite3.Connection) -> bool:
        job = store.start_next(db, int(time.time()))
        if job is None:
            return False
        last_attempt = job["attempts"] > len(RETRY_DELAYS)
        try:
            if job["attempts"] > len(RETRY_DELAYS) + 1:
                raise JobFailed("Processing stopped unexpectedly several times.", temporary=False)
            self._process(db, job["document_id"])
        except Exception as error:
            if self._stopping.is_set():
                store.forget_attempt(db, job["id"])
                return True
            if isinstance(error, JobFailed):
                message, temporary = str(error), error.temporary
            else:
                logger.exception("Document %s could not be processed", job["document_id"])
                message, temporary = "Something unexpected went wrong. See the app's log.", False
            if temporary and not last_attempt:
                delay = RETRY_DELAYS[job["attempts"] - 1]
                self._report(db, job["document_id"], "waiting", f"{message} Trying again soon.")
                store.postpone(db, job["id"], int(time.time()) + delay)
                return True
            self._report(db, job["document_id"], "failed", message)
        store.finish(db, job["id"])
        return True
