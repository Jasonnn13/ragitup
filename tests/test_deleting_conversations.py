import re

import pytest
from fastapi.testclient import TestClient

from ragitup.assistants.cleaner import Cleaner
from ragitup.db import Connection
from tests.conftest import FORM
from tests.test_assistants import chat

QUESTIONS = "/assistants/1/questions"
DAY = 86_400


def asked(client: TestClient, assistant: int = 1) -> list[str]:
    """Return the questions in the list, newest first."""
    page = client.get(f"/assistants/{assistant}/questions").text
    return re.findall(r'\?conversation=[^"]+">(.*?)</a>', page)


def test_one_conversation_can_be_deleted(assistant: TestClient, db: Connection) -> None:
    first = chat(assistant, "Vacation days?")[-1]["conversation"]
    chat(assistant, "Every employee?", first)
    second = chat(assistant, "A year?")[-1]["conversation"]
    assert "Delete this conversation" in assistant.get(f"/assistants/1?conversation={first}").text
    delete = "/assistants/1/chat/delete"
    assert assistant.post(delete, data={"conversation": first}).status_code == 303
    assert asked(assistant) == ["A year?"]
    assert assistant.get(f"/assistants/1?conversation={first}").status_code == 404
    # Nothing of it stays, also not the passages it used.
    for table in ("message", "citation", "answer_search"):
        [left] = db.execute(f"SELECT count(*) AS count FROM {table}").fetchall()  # noqa: S608
        assert left["count"] == 1, table
    for token in (first, "guess", ""):
        assert assistant.post(delete, data={"conversation": token}).status_code == 404
    assistant.post("/assistants/new", data=FORM | {"name": "Other"})
    other = assistant.post("/assistants/2/chat/delete", data={"conversation": second})
    assert other.status_code == 404
    assert asked(assistant) == ["A year?"]


def test_all_conversations_of_one_assistant_can_be_deleted(assistant: TestClient) -> None:
    assistant.post("/assistants/new", data=FORM | {"name": "Other"})
    chat(assistant, "Vacation days?")
    chat(assistant, "A year?")
    chat(assistant, "Vacation days?", assistant=2)
    assert assistant.post(f"{QUESTIONS}/delete").status_code == 303
    assert asked(assistant) == []
    assert asked(assistant, 2) == ["Vacation days?"]


def test_old_conversations_are_deleted_automatically(assistant: TestClient, db: Connection) -> None:
    assistant.app.state.cleaner.stop()  # type: ignore[attr-defined]
    cleaner = Cleaner(assistant.app.state.database)  # type: ignore[attr-defined]
    assistant.post("/assistants/new", data=FORM | {"name": "Other"})
    old = chat(assistant, "Vacation days?")[-1]["conversation"]
    chat(assistant, "Vacation days?", assistant=2)
    db.execute("UPDATE message SET created_at = created_at - %s", (31 * DAY,))
    continued = chat(assistant, "Every employee?")[-1]["conversation"]
    db.execute("UPDATE message SET created_at = created_at - %s", (31 * DAY,))
    chat(assistant, "A year?", continued)

    cleaner.run_next(db)
    assert len(asked(assistant)) == 3
    assert assistant.post(f"{QUESTIONS}/keep", data={"days": "30"}).status_code == 303
    assert (
        'name="days" type="number" min="0" max="3650" value="30"' in assistant.get(QUESTIONS).text
    )
    cleaner.run_next(db)
    # A conversation with a new question stays whole. The other assistant keeps everything.
    assert asked(assistant) == ["A year?", "Every employee?"]
    assert assistant.get(f"/assistants/1?conversation={old}").status_code == 404
    assert len(asked(assistant, 2)) == 1
    # Other settings do not turn it off.
    assert assistant.post("/assistants/1/settings", data=FORM).status_code == 303
    assert 'value="30"' in assistant.get(QUESTIONS).text


@pytest.mark.parametrize("days", ["", "-1", "3651", "soon"])
def test_bad_number_of_days_is_explained(assistant: TestClient, days: str) -> None:
    response = assistant.post(f"{QUESTIONS}/keep", data={"days": days})
    assert response.status_code == 400
    assert "Days must be a whole number from 0 to 3650." in response.text
