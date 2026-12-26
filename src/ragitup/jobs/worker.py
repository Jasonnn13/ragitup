import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path

from ragitup.db import connect
from ragitup.jobs import store

logger = logging.getLogger(__name__)

# How many seconds to wait after each failed attempt before trying again.
RETRY_DELAYS = (5, 15, 60, 300)


class JobFailed(Exception):
    """The work cannot be done. A temporary failure is tried again."""

    def __init__(self, message: str, temporary: bool) -> None:
        super().__init__(message)
        self.temporary = temporary


class Worker:
    """Processes one document at a time in a background thread."""

    def __init__(
        self,
        database: Path,
        process: Callable[[sqlite3.Connection, int], None],
        report: Callable[[sqlite3.Connection, int, str, str], None],
    ) -> None:
        """report receives the document ID, its new status and a message."""
        self._database = database
        self._process = process
        self._report = report
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()
        # Unfinished work stays in the job table and starts again next time.
        self._thread.join(timeout=5)

    def _run(self) -> None:
        db = connect(self._database)
        try:
            while not self._stopping.is_set():
                self._wake.clear()
                try:
                    worked = self.run_next(db)
                except sqlite3.Error:
                    logger.exception("The job table could not be used")
                    worked = False
                if not worked:
                    self._wake.wait(timeout=2)
        finally:
            db.close()

    def run_next(self, db: sqlite3.Connection) -> bool:
        """Run one job. Return False if there was nothing to do."""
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
