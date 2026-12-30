import logging

from ragitup.db import Connection, Database, Row
from ragitup.jobs.loop import Loop
from ragitup.knowledge.service import Tools
from ragitup.providers.client import ProviderError
from ragitup.retrieval.index import IndexUnavailable
from ragitup.testing import store
from ragitup.testing.service import check
from ragitup.testing.store import Verdict
from ragitup.websearch.tavily import WebSearchError

logger = logging.getLogger(__name__)

# How many seconds to wait after a temporary problem. Free models allow few requests per minute.
RETRY_DELAYS = (5, 20, 60)
# After this many failures in a row, the other tests would fail too.
MAX_FAILURES_IN_A_ROW = 3


class Stopping(Exception):
    """The app is being stopped. The test is asked again on the next start."""


class Tester(Loop):
    """Asks one test question at a time in a background thread."""

    def __init__(self, database: Database, tools: Tools) -> None:
        super().__init__(database, idle_seconds=30)
        self._tools = tools

    def run_next(self, db: Connection) -> bool:
        test = store.next_waiting(db)
        if test is None:
            return False
        try:
            verdict = self._check(db, test)
        except Exception as error:
            if self._stopping.is_set():
                return True
            if isinstance(error, (ProviderError, IndexUnavailable, WebSearchError)):
                reason = str(error)
            else:
                logger.exception("Test %s could not be checked", test["test_id"])
                reason = "Something unexpected went wrong. See the app's log."
            store.save_failure(db, test["id"], reason)
            if store.failures_in_a_row(db, test["run_id"]) >= MAX_FAILURES_IN_A_ROW:
                store.end_run(db, test["run_id"], "failed", reason)
            return True
        store.save_verdict(db, test["id"], verdict)
        return True

    def _check(self, db: Connection, test: Row) -> Verdict:
        for delay in RETRY_DELAYS:
            try:
                return check(db, self._tools, test)
            except IndexUnavailable:
                pass
            except ProviderError as error:
                if not error.temporary:
                    raise
            if self._stopping.wait(delay):
                raise Stopping
        return check(db, self._tools, test)
