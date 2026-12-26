import logging
import queue
import sqlite3
import threading

import httpx

from ragitup.crypto import Vault
from ragitup.tracing.langfuse import LangfuseError
from ragitup.tracing.service import open_langfuse
from ragitup.tracing.trace import Trace

logger = logging.getLogger(__name__)

# Traces that wait to be sent. Each holds the text of several passages.
MAX_WAITING = 100
STOP_SECONDS = 5


class Tracer:
    """Sends traces to Langfuse in a background thread, so no answer waits for it."""

    # shortcut: a trace is sent once and only kept in memory, so it is lost while Langfuse is
    # down. Store waiting traces when somebody needs all of them.

    def __init__(self, vault: Vault, http: httpx.Client) -> None:
        self._vault = vault
        self._http = http
        self._waiting: queue.Queue[tuple[sqlite3.Row, Trace] | None] = queue.Queue(MAX_WAITING)
        self._thread = threading.Thread(target=self._run, name="Tracer", daemon=True)
        # Why the latest trace could not be sent, or "".
        self.problem = ""

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Send what is waiting, but do not hold up the app for long."""
        try:
            self._waiting.put(None, timeout=STOP_SECONDS)
        except queue.Full:
            return
        self._thread.join(STOP_SECONDS)

    def send(self, settings: sqlite3.Row, trace: Trace) -> None:
        try:
            self._waiting.put_nowait((settings, trace))
        except queue.Full:
            self._report("Langfuse is too slow, so some questions were not sent.")

    def _run(self) -> None:
        while (item := self._waiting.get()) is not None:
            settings, trace = item
            try:
                open_langfuse(settings, self._vault, self._http).send(trace)
                self.problem = ""
            except LangfuseError as error:
                self._report(str(error))
            except Exception:
                logger.exception("A trace could not be sent")
                self.problem = "Something unexpected went wrong. See the app's log."

    def _report(self, problem: str) -> None:
        self.problem = problem
        logger.warning("A trace was not sent: %s", problem)
