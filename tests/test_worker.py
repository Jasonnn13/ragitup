import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from ragitup.db import connect, migrate
from ragitup.jobs import store
from ragitup.jobs.worker import RETRY_DELAYS, JobFailed, Worker
from ragitup.knowledge.store import add_document, add_knowledge_base, get_document, set_status


@pytest.fixture
def db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(tmp_path / "test.db")
    migrate(connection)
    add_knowledge_base(connection, "Handbook", "1:acme/embed")
    with connection:
        document_id = add_document(connection, 1, "a.txt", "txt", 1)
        store.enqueue(connection, document_id)
    yield connection
    connection.close()


def status(db: sqlite3.Connection) -> tuple[str, str]:
    document = get_document(db, 1)
    assert document is not None
    return document["status"], document["error"]


def jobs(db: sqlite3.Connection) -> int:
    count: int = db.execute("SELECT count(*) FROM job").fetchone()[0]
    return count


def worker(tmp_path: Path, error: Exception | None) -> Worker:
    def process(db: sqlite3.Connection, document_id: int) -> None:
        if error:
            raise error

    return Worker(tmp_path / "test.db", process, set_status)


def test_finished_job_is_removed(db: sqlite3.Connection, tmp_path: Path) -> None:
    assert worker(tmp_path, None).run_next(db)
    assert jobs(db) == 0
    assert not worker(tmp_path, None).run_next(db)


def test_permanent_failure_is_reported_at_once(db: sqlite3.Connection, tmp_path: Path) -> None:
    worker(tmp_path, JobFailed("Damaged.", temporary=False)).run_next(db)
    assert status(db) == ("failed", "Damaged.")
    assert jobs(db) == 0


def test_temporary_failure_is_retried_and_finally_reported(
    db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    failing = worker(tmp_path, JobFailed("Offline.", temporary=True))
    for delay in RETRY_DELAYS:
        assert failing.run_next(db)
        assert status(db) == ("waiting", "Offline. Trying again soon.")
        assert not failing.run_next(db)
        now += delay
    assert failing.run_next(db)
    assert status(db) == ("failed", "Offline.")
    assert jobs(db) == 0


def test_unexpected_error_is_logged_and_reported(
    db: sqlite3.Connection, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    worker(tmp_path, RuntimeError("bug")).run_next(db)
    assert status(db)[0] == "failed"
    assert "bug" in caplog.text


def test_job_that_keeps_stopping_the_app_is_given_up(
    db: sqlite3.Connection, tmp_path: Path
) -> None:
    for _ in range(len(RETRY_DELAYS) + 1):
        store.start_next(db, int(time.time()))
    worker(tmp_path, None).run_next(db)
    assert status(db) == ("failed", "Processing stopped unexpectedly several times.")


def test_waiting_document_is_queued_only_once(db: sqlite3.Connection) -> None:
    with db:
        store.enqueue(db, 1)
    assert jobs(db) == 1


def test_document_changed_during_processing_is_queued_again(db: sqlite3.Connection) -> None:
    store.start_next(db, int(time.time()))
    with db:
        store.enqueue(db, 1)
    assert jobs(db) == 2
