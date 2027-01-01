import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from ragitup.accounts.store import add_first_account
from ragitup.db import Connection, Database, migrate, single
from ragitup.jobs import store
from ragitup.jobs.loop import Loop
from ragitup.jobs.worker import RETRY_DELAYS, JobFailed, Worker
from ragitup.knowledge.service import process_again
from ragitup.knowledge.store import add_document, add_knowledge_base, get_document, set_status


@pytest.fixture
def db(db: Connection) -> Connection:
    migrate(db)
    add_first_account(db, "ada", "hash")
    add_knowledge_base(db, 1, "Handbook", "1:acme/embed")
    with db.transaction():
        document_id = add_document(db, 1, "a.txt", "txt", 1)
        store.enqueue(db, document_id)
    return db


def status(db: Connection) -> tuple[str, str]:
    document = get_document(db, 1)
    assert document is not None
    return document["status"], document["error"]


def jobs(db: Connection) -> int:
    count: int = single(db, "SELECT count(*) AS jobs FROM job")["jobs"]
    return count


def worker(database: Database, error: Exception | None) -> Worker:
    def process(db: Connection, document_id: int) -> None:
        if error:
            raise error

    return Worker(database, process, set_status)


def test_finished_job_is_removed(db: Connection, database: Database) -> None:
    assert worker(database, None).run_next(db)
    assert jobs(db) == 0
    assert not worker(database, None).run_next(db)


def test_permanent_failure_is_reported_at_once(db: Connection, database: Database) -> None:
    worker(database, JobFailed("Damaged.", temporary=False)).run_next(db)
    assert status(db) == ("failed", "Damaged.")
    assert jobs(db) == 0


def test_temporary_failure_is_retried_and_finally_reported(
    db: Connection, database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    failing = worker(database, JobFailed("Offline.", temporary=True))
    for delay in RETRY_DELAYS:
        assert failing.run_next(db)
        assert status(db) == ("waiting", "Offline. Trying again soon.")
        assert not failing.run_next(db)
        now += delay
    assert failing.run_next(db)
    assert status(db) == ("failed", "Offline.")
    assert jobs(db) == 0


def test_unexpected_error_is_logged_and_reported(
    db: Connection, database: Database, caplog: pytest.LogCaptureFixture
) -> None:
    worker(database, RuntimeError("bug")).run_next(db)
    assert status(db)[0] == "failed"
    assert "bug" in caplog.text


def test_job_that_keeps_stopping_the_app_is_given_up(db: Connection, database: Database) -> None:
    for _ in range(len(RETRY_DELAYS) + 1):
        store.start_next(db, int(time.time()))
    worker(database, None).run_next(db)
    assert status(db) == ("failed", "Processing stopped unexpectedly several times.")


def test_waiting_document_is_queued_only_once(db: Connection) -> None:
    with db.transaction():
        store.enqueue(db, 1)
    assert jobs(db) == 1


def test_document_changed_during_processing_is_queued_again(db: Connection) -> None:
    store.start_next(db, int(time.time()))
    with db.transaction():
        store.enqueue(db, 1)
    assert jobs(db) == 2


def test_file_can_be_deleted_while_it_is_processed_again(
    db: Connection, database: Database
) -> None:
    def again() -> None:
        with database.connection() as other:
            process_again(other, [1])

    with ThreadPoolExecutor() as pool:
        with db.transaction():
            db.execute("SELECT id FROM document WHERE id = 1 FOR UPDATE")
            waiting = pool.submit(again)
            time.sleep(0.3)  # So that the other one has reached this file.
            db.execute("DELETE FROM document WHERE id = 1")
        waiting.result(timeout=10)
    assert jobs(db) == 0


def test_background_work_goes_on_after_an_unexpected_error(
    database: Database, caplog: pytest.LogCaptureFixture
) -> None:
    done = threading.Event()

    class Unlucky(Loop):
        failed = False

        def run_next(self, db: Connection) -> bool:
            if not self.failed:
                self.failed = True
                raise ValueError("bad luck")
            done.set()
            return False

    loop = Unlucky(database, idle_seconds=0.01)
    loop.start()
    try:
        assert done.wait(5)
    finally:
        loop.stop()
    assert "bad luck" in caplog.text
