import sqlite3
from dataclasses import dataclass

KEPT_RUNS = 10

# The result of the same test in the run before. A changed test cannot be compared.
_BEFORE = """
    LEFT JOIN test_result AS before
        ON before.run_id = (
            SELECT max(id) FROM test_run AS earlier
            WHERE earlier.assistant_id = test_run.assistant_id AND earlier.id < test_run.id
        )
        AND before.test_id = test_result.test_id
        AND before.question = test_result.question
        AND before.expected = test_result.expected
"""


@dataclass(frozen=True)
class Verdict:
    answer: str
    # None: not checked.
    file_found: bool | None
    correct: bool | None
    reason: str


def list_tests(db: sqlite3.Connection, assistant_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM test_question WHERE assistant_id = ? ORDER BY id", (assistant_id,)
    ).fetchall()


def get_test(db: sqlite3.Connection, assistant_id: int, test_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = db.execute(
        "SELECT * FROM test_question WHERE id = ? AND assistant_id = ?", (test_id, assistant_id)
    ).fetchone()
    return row


def add_test(
    db: sqlite3.Connection, assistant_id: int, question: str, expected: str, document_name: str
) -> None:
    with db:
        db.execute(
            "INSERT INTO test_question (assistant_id, question, expected, document_name)"
            " VALUES (?, ?, ?, ?)",
            (assistant_id, question, expected, document_name),
        )


def change_test(
    db: sqlite3.Connection, test_id: int, question: str, expected: str, document_name: str
) -> None:
    with db:
        db.execute(
            "UPDATE test_question SET question = ?, expected = ?, document_name = ? WHERE id = ?",
            (question, expected, document_name, test_id),
        )


def delete_test(db: sqlite3.Connection, test_id: int) -> None:
    with db:
        db.execute("DELETE FROM test_question WHERE id = ?", (test_id,))


def list_files(db: sqlite3.Connection, assistant_id: int) -> list[str]:
    """Return the names of all files that the assistant may use."""
    rows = db.execute(
        "SELECT DISTINCT document.name FROM document"
        " JOIN assistant_knowledge_base USING (knowledge_base_id)"
        " WHERE assistant_id = ? ORDER BY document.name COLLATE NOCASE",
        (assistant_id,),
    )
    return [row["name"] for row in rows]


def count_search_models(db: sqlite3.Connection, assistant_id: int) -> int:
    count: int = db.execute(
        "SELECT count(DISTINCT embedding_model) FROM knowledge_base"
        " JOIN assistant_knowledge_base ON knowledge_base_id = knowledge_base.id"
        " WHERE assistant_id = ?",
        (assistant_id,),
    ).fetchone()[0]
    return count


def start_run(db: sqlite3.Connection, assistant_id: int) -> bool:
    """Plan a run of all tests. Return False if one is already running or there are no tests."""
    with db:
        run_id = db.execute(
            "INSERT INTO test_run (assistant_id) SELECT :id"
            " WHERE EXISTS (SELECT 1 FROM test_question WHERE assistant_id = :id)"
            " AND NOT EXISTS"
            " (SELECT 1 FROM test_run WHERE assistant_id = :id AND status = 'running')"
            " RETURNING id",
            {"id": assistant_id},
        ).fetchone()
        if run_id is None:
            return False
        db.execute(
            "INSERT INTO test_result (run_id, test_id, question, expected, document_name)"
            " SELECT ?, id, question, expected, document_name FROM test_question"
            " WHERE assistant_id = ? ORDER BY id",
            (run_id["id"], assistant_id),
        )
        db.execute(
            "DELETE FROM test_run WHERE assistant_id = ? AND id NOT IN"
            " (SELECT id FROM test_run WHERE assistant_id = ? ORDER BY id DESC LIMIT ?)",
            (assistant_id, assistant_id, KEPT_RUNS),
        )
    return True


def end_run(db: sqlite3.Connection, run_id: int, status: str, message: str = "") -> None:
    with db:
        db.execute(
            "UPDATE test_run SET status = ?, message = ? WHERE id = ? AND status = 'running'",
            (status, message, run_id),
        )


def next_waiting(db: sqlite3.Connection) -> sqlite3.Row | None:
    """Return the next test to check, with its assistant's ID."""
    row: sqlite3.Row | None = db.execute(
        "SELECT test_result.*, assistant_id FROM test_result"
        " JOIN test_run ON test_run.id = run_id"
        " WHERE test_run.status = 'running' AND test_result.status = 'waiting'"
        " ORDER BY test_result.id LIMIT 1"
    ).fetchone()
    return row


def save_verdict(db: sqlite3.Connection, result_id: int, verdict: Verdict) -> None:
    with db:
        db.execute(
            "UPDATE test_result SET status = 'checked', answer = ?, file_found = ?, correct = ?,"
            " reason = ? WHERE id = ?",
            (verdict.answer, verdict.file_found, verdict.correct, verdict.reason, result_id),
        )
        _end_if_complete(db, result_id)


def save_failure(db: sqlite3.Connection, result_id: int, reason: str) -> None:
    with db:
        db.execute(
            "UPDATE test_result SET status = 'failed', reason = ? WHERE id = ?",
            (reason, result_id),
        )
        _end_if_complete(db, result_id)


def failures_in_a_row(db: sqlite3.Connection, run_id: int) -> int:
    """Count how many of the latest tests of a run could not be checked."""
    count: int = db.execute(
        "SELECT count(*) FROM test_result WHERE run_id = :run AND status = 'failed'"
        " AND id > (SELECT coalesce(max(id), 0) FROM test_result"
        " WHERE run_id = :run AND status = 'checked')",
        {"run": run_id},
    ).fetchone()[0]
    return count


def list_runs(db: sqlite3.Connection, assistant_id: int) -> list[sqlite3.Row]:
    """Return the runs with their scores, newest first."""
    return db.execute(
        "SELECT test_run.*, datetime(started_at, 'unixepoch') AS started, count(*) AS tests,"  # noqa: S608
        " sum(test_result.status != 'waiting') AS asked,"
        " count(test_result.correct) AS judged, total(test_result.correct) AS correct,"
        " count(test_result.file_found) AS files, total(test_result.file_found) AS files_found,"
        " total(test_result.correct > before.correct) AS better,"
        " total(test_result.correct < before.correct) AS worse"
        f" FROM test_run JOIN test_result ON test_result.run_id = test_run.id {_BEFORE}"
        " WHERE test_run.assistant_id = ? GROUP BY test_run.id ORDER BY test_run.id DESC",
        (assistant_id,),
    ).fetchall()


def list_verdicts(db: sqlite3.Connection, assistant_id: int) -> list[sqlite3.Row]:
    """Return the results of all runs, without the texts."""
    return db.execute(
        "SELECT test_result.id, run_id, test_id, test_result.status, correct, file_found"
        " FROM test_result JOIN test_run ON test_run.id = run_id WHERE assistant_id = ?",
        (assistant_id,),
    ).fetchall()


def list_results(db: sqlite3.Connection, run_id: int) -> list[sqlite3.Row]:
    """Return the results of a run, wrong ones first, each with the verdict of the run before."""
    return db.execute(
        "SELECT test_result.*, before.correct AS before"  # noqa: S608
        f" FROM test_run JOIN test_result ON test_result.run_id = test_run.id {_BEFORE}"
        " WHERE test_run.id = ? ORDER BY coalesce(test_result.correct, 0.5), test_result.id",
        (run_id,),
    ).fetchall()


def _end_if_complete(db: sqlite3.Connection, result_id: int) -> None:
    db.execute(
        "UPDATE test_run SET status = 'done'"
        " WHERE id = (SELECT run_id FROM test_result WHERE id = ?) AND status = 'running'"
        " AND NOT EXISTS"
        " (SELECT 1 FROM test_result WHERE run_id = test_run.id AND status = 'waiting')",
        (result_id,),
    )
