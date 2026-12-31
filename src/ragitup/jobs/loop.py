import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from ragitup.db import Connection, Database

logger = logging.getLogger(__name__)


class Busy(Exception):
    """The current piece of work did not end in time."""


class Loop:
    """Does one piece of work after another in a background thread."""

    def __init__(self, database: Database, idle_seconds: float) -> None:
        self._database = database
        self._idle_seconds = idle_seconds
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._paused = False
        # Held during each piece of work.
        self._turn = threading.Lock()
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

    @contextmanager
    def paused(self, timeout: float) -> Iterator[None]:
        """Wait for the current piece of work, and do nothing more until the end of the block."""
        self._paused = True
        try:
            if not self._turn.acquire(timeout=timeout):
                raise Busy
            try:
                yield
            finally:
                self._turn.release()
        finally:
            self._paused = False
            self.wake()

    def run_next(self, db: Connection) -> bool:
        """Do one piece of work. Return False if there was nothing to do."""
        raise NotImplementedError

    def _run(self) -> None:
        while not self._stopping.is_set():
            self._wake.clear()
            try:
                with self._turn, self._database.connection() as db:
                    worked = not self._paused and self.run_next(db)
            except Exception:
                # Usually the database. Nothing starts the thread again if it ends.
                logger.exception("%s could not do its work", type(self).__name__)
                worked = False
            if not worked:
                self._wake.wait(timeout=self._idle_seconds)
