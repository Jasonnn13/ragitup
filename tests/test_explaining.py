from fastapi.testclient import TestClient

from ragitup.db import Connection, single
from tests.conftest import LEAVE, Outside
from tests.test_assistants import chat
from tests.test_testing import Model, add, run


def test_search_of_each_answer_is_recorded(
    assistant: TestClient, outside: Outside, db: Connection
) -> None:
    outside.reply = Model()
    chat(assistant, "How many vacation days?")
    add(assistant)
    run(assistant)
    records = db.execute("SELECT * FROM answer_search ORDER BY message_id").fetchall()
    assert [(row["message_id"], row["result_id"]) for row in records] == [(1, None), (None, 1)]
    passage = single(db, "SELECT point_id, text FROM chunk")
    assert passage["text"] == LEAVE.decode()
    for row in records:
        assert row["question"] == "How many vacation days?"
        assert (row["threshold"], row["candidates"], row["top_n"]) == (0.2, 64, 8)
        [[point_id, *scores]] = row["compared"]
        assert point_id == passage["point_id"]
        assert len(scores) == 3
    db.execute("DELETE FROM conversation")
    db.execute("DELETE FROM test_run")
    assert db.execute("SELECT 1 FROM answer_search").fetchall() == []
