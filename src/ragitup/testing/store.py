from dataclasses import dataclass

from ragitup.db import Connection, Row, as_text, single
from ragitup.explaining.store import save_searches
from ragitup.retrieval.search import Search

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
    searches: list[Search]


def list_tests(db: Connection, assistant_id: int) -> list[Row]:
    return db.execute(
        "SELECT * FROM test_question WHERE assistant_id = %s ORDER BY id", (assistant_id,)
    ).fetchall()


def get_test(db: Connection, assistant_id: int, test_id: int) -> Row | None:
    row: Row | None = db.execute(
        "SELECT * FROM test_question WHERE id = %s AND assistant_id = %s",
        (test_id, assistant_id),
    ).fetchone()
    return row


def add_test(
    db: Connection, assistant_id: int, question: str, expected: str, document_name: str
) -> None:
    with db.transaction():
        db.execute(
            "INSERT INTO test_question (assistant_id, question, expected, document_name)"
            " VALUES (%s, %s, %s, %s)",
            (assistant_id, question, expected, document_name),
        )


def change_test(
    db: Connection, test_id: int, question: str, expected: str, document_name: str
) -> None:
    with db.transaction():
        db.execute(
            "UPDATE test_question SET question = %s, expected = %s, document_name = %s"
            " WHERE id = %s",
            (question, expected, document_name, test_id),
        )


def delete_test(db: Connection, test_id: int) -> None:
    with db.transaction():
        db.execute("DELETE FROM test_question WHERE id = %s", (test_id,))


def list_files(db: Connection, assistant_id: int) -> list[str]:
    """Return the names of all files that the assistant may use."""
    rows = db.execute(
        "SELECT document.name FROM document"
        " JOIN assistant_knowledge USING (knowledge_base_id)"
        " WHERE assistant_id = %s GROUP BY document.name ORDER BY lower(document.name)",
        (assistant_id,),
    )
    return [row["name"] for row in rows]


def count_embedding_models(db: Connection, assistant_id: int) -> int:
    count: int = single(
        db,
        "SELECT count(DISTINCT embedding_model) AS count FROM knowledge_base"
        " JOIN assistant_knowledge ON knowledge_base_id = knowledge_base.id"
        " WHERE assistant_id = %s",
        (assistant_id,),
    )["count"]
    return count


def start_run(
    db: Connection, assistant_id: int, llm: str, thorough: bool = False, search_web: bool = False
) -> bool:
    """Plan a run of all tests with this answer model.

    Return False if one is already running or there are no tests.
    """
    with db.transaction():
        run_id = db.execute(
            "INSERT INTO test_run (assistant_id, llm, thorough, search_web)"
            " SELECT %(id)s, %(llm)s, %(thorough)s, %(search_web)s"
            " WHERE EXISTS (SELECT 1 FROM test_question WHERE assistant_id = %(id)s)"
            " ON CONFLICT DO NOTHING RETURNING id",
            {
                "id": assistant_id,
                "llm": llm,
                "thorough": thorough,
                "search_web": search_web,
            },
        ).fetchone()
        if run_id is None:
            return False
        db.execute(
            "INSERT INTO test_result (run_id, test_id, question, expected, document_name)"
            " SELECT %s, id, question, expected, document_name FROM test_question"
            " WHERE assistant_id = %s ORDER BY id",
            (run_id["id"], assistant_id),
        )
        db.execute(
            "DELETE FROM test_run WHERE assistant_id = %s AND id NOT IN"
            " (SELECT id FROM test_run WHERE assistant_id = %s ORDER BY id DESC LIMIT %s)",
            (assistant_id, assistant_id, KEPT_RUNS),
        )
    return True


def end_run(db: Connection, run_id: int, status: str, message: str = "") -> None:
    with db.transaction():
        db.execute(
            "UPDATE test_run SET status = %s, message = %s WHERE id = %s AND status = 'running'",
            (status, message, run_id),
        )


def next_waiting(db: Connection) -> Row | None:
    """Return the next test to check, with its assistant's ID, the model and kind of answer."""
    row: Row | None = db.execute(
        "SELECT test_result.*, assistant_id, llm, thorough, search_web FROM test_result"
        " JOIN test_run ON test_run.id = run_id"
        " WHERE test_run.status = 'running' AND test_result.status = 'waiting'"
        " ORDER BY test_result.id LIMIT 1"
    ).fetchone()
    return row


def save_verdict(db: Connection, result_id: int, verdict: Verdict) -> None:
    with db.transaction():
        saved = db.execute(
            "UPDATE test_result SET status = 'checked', answer = %s, file_found = %s, correct = %s,"
            " reason = %s WHERE id = %s",
            (verdict.answer, verdict.file_found, verdict.correct, verdict.reason, result_id),
        )
        if not saved.rowcount:
            return  # Someone deleted the assistant meanwhile.
        save_searches(db, verdict.searches, result_id=result_id)
        _end_if_complete(db, result_id)


def save_failure(db: Connection, result_id: int, reason: str) -> None:
    with db.transaction():
        db.execute(
            "UPDATE test_result SET status = 'failed', reason = %s WHERE id = %s",
            (reason, result_id),
        )
        _end_if_complete(db, result_id)


def failures_in_a_row(db: Connection, run_id: int) -> int:
    """Count how many of the latest tests of a run could not be checked."""
    count: int = single(
        db,
        "SELECT count(*) AS count FROM test_result WHERE run_id = %(run)s AND status = 'failed'"
        " AND id > (SELECT coalesce(max(id), 0) FROM test_result"
        " WHERE run_id = %(run)s AND status = 'checked')",
        {"run": run_id},
    )["count"]
    return count


def list_runs(db: Connection, assistant_id: int) -> list[Row]:
    """Return the runs with their scores, newest first."""
    return db.execute(
        f"SELECT test_run.*, {as_text('started_at')} AS started, count(*) AS tests,"  # noqa: S608
        " count(*) FILTER (WHERE test_result.status <> 'waiting') AS asked,"
        " count(test_result.correct) AS judged,"
        " count(*) FILTER (WHERE test_result.correct) AS correct,"
        " count(test_result.file_found) AS files,"
        " count(*) FILTER (WHERE test_result.file_found) AS files_found,"
        " count(*) FILTER (WHERE test_result.correct AND NOT before.correct) AS better,"
        " count(*) FILTER (WHERE NOT test_result.correct AND before.correct) AS worse"
        f" FROM test_run JOIN test_result ON test_result.run_id = test_run.id {_BEFORE}"
        " WHERE test_run.assistant_id = %s GROUP BY test_run.id ORDER BY test_run.id DESC",
        (assistant_id,),
    ).fetchall()


def list_verdicts(db: Connection, assistant_id: int) -> list[Row]:
    """Return the results of all runs, without the texts."""
    return db.execute(
        "SELECT test_result.id, run_id, test_id, test_result.status, correct, file_found"
        " FROM test_result JOIN test_run ON test_run.id = run_id WHERE assistant_id = %s",
        (assistant_id,),
    ).fetchall()


def get_result(db: Connection, assistant_id: int, result_id: int) -> Row | None:
    row: Row | None = db.execute(
        "SELECT test_result.* FROM test_result JOIN test_run ON test_run.id = run_id"
        " WHERE test_result.id = %s AND assistant_id = %s",
        (result_id, assistant_id),
    ).fetchone()
    return row


def list_results(db: Connection, run_id: int) -> list[Row]:
    """Return the results of a run, wrong ones first, each with the verdict of the run before."""
    return db.execute(
        "SELECT test_result.*, before.correct AS before"  # noqa: S608
        f" FROM test_run JOIN test_result ON test_result.run_id = test_run.id {_BEFORE}"
        " WHERE test_run.id = %s"
        " ORDER BY test_result.correct IS TRUE, test_result.correct IS NULL, test_result.id",
        (run_id,),
    ).fetchall()


def _end_if_complete(db: Connection, result_id: int) -> None:
    db.execute(
        "UPDATE test_run SET status = 'done'"
        " WHERE id = (SELECT run_id FROM test_result WHERE id = %s) AND status = 'running'"
        " AND NOT EXISTS"
        " (SELECT 1 FROM test_result WHERE run_id = test_run.id AND status = 'waiting')",
        (result_id,),
    )
