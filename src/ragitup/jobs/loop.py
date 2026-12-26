import logging
import sqlite3
import threading
from pathlib import Path

from ragitup.db import connect

logger = logging.getLogger(__name__)


class Loop:
    """Does one piece of work after another in a background thread."""

    def __init__(self, database: Path, idle_seconds: float) -> None:
        self._database = database
        self._idle_seconds = idle_seconds
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name=type(self).__name__, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()
        # Unfinished work is recorded in the database and starts again next time.
        self._thread.join(timeout=5)

    def run_next(self, db: sqlite3.Connection) -> bool:
        """Do one piece of work. Return False if there was nothing to do."""
        raise NotImplementedError

    def _run(self) -> None:
        db = connect(self._database)
        try:
            while not self._stopping.is_set():
                self._wake.clear()
                try:
                    worked = self.run_next(db)
                except sqlite3.Error:
                    logger.exception("The database could not be used")
                    worked = False
                if not worked:
                    self._wake.wait(timeout=self._idle_seconds)
        finally:
            db.close()
