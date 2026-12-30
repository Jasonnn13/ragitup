import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.db import Connection, single
from tests.conftest import FORM, LEAVE, Outside, chat_events, openrouter, upload, wait_for_files
from tests.test_assistants import change, chat, says
from tests.test_testing import Model, add, run, words

QUESTION = "How many vacation days?"
EXPECTED = "25 vacation days a year"
ALL_STEPS = [
    "The text is in the assistant's knowledge",
    "The search found it",
    "It scored high enough",
    "The answer model used it",
]


def why(client: TestClient, answer: dict[str, str]) -> str:
    link: str = re.findall(r'href="([^"]+/why)"', answer["html"])[0]
    return link


def explain(client: TestClient, link: str, expected: str = EXPECTED, **fields: str) -> str:
    response = client.post(link, data={"expected": expected} | fields)
    assert response.status_code == 200, response.text
    page: str = response.text
    return page


def failed_step(page: str) -> int:
    """Return the number of the step that went wrong, and check the steps around it."""
    states = re.findall(r'<li class="(done|failed|open)">', page)
    failed = states.index("failed")
    assert states == ["done"] * failed + ["failed"] + ["open"] * (3 - failed)
    return failed + 1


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


def test_missing_text(assistant: TestClient) -> None:
    link = why(assistant, chat(assistant, "Who books trains?")[-1])
    page = explain(assistant, link, "The front desk books trains")
    assert failed_step(page) == 1
    assert "No passage in the knowledge bases you can open contains this answer." in page
    assert "The passage with the answer" not in page


def test_text_that_was_not_found(assistant: TestClient) -> None:
    upload(assistant, "days.txt", b"How many vacation days? Ask the vacation days team.")
    change(assistant, candidates="1", top_n="1")
    link = why(assistant, chat(assistant, QUESTION)[-1])
    page = explain(assistant, link)
    assert failed_step(page) == 2
    assert "The search compared 1 passage, and this one was not among them." in page
    assert "Raise “Passages to compare” from 1 to 4." in page
    change(assistant, candidates="4", top_n="1")
    assert "The settings have changed since this answer." in explain(assistant, link)


def test_text_that_scored_too_low(assistant: TestClient) -> None:
    change(assistant, threshold="100")
    link = why(assistant, chat(assistant, QUESTION)[-1])
    page = explain(assistant, link)
    assert failed_step(page) == 3
    [score, lower] = re.findall(r"It scored (\d+)%.*?Lower “Lowest score” to (\d+)%", page, re.S)[0]
    assert score == lower
    # The advice works.
    change(assistant, threshold=lower)
    assert "The settings have changed since this answer." in explain(assistant, link)
    assert "leave.txt" in chat(assistant, QUESTION)[-1]["html"]


def test_text_that_others_pushed_out(assistant: TestClient) -> None:
    upload(assistant, "days.txt", b"How many vacation days? Ask the vacation days team.")
    change(assistant, top_n="1", threshold="0")
    link = why(assistant, chat(assistant, QUESTION)[-1])
    page = explain(assistant, link)
    assert failed_step(page) == 3
    assert "That is place 2, but only the best 1 are used." in page
    assert "Raise “Passages to return” from 1 to 2." in page
    assert "Lowest score" not in page


def test_text_that_the_model_ignored(assistant: TestClient, outside: Outside) -> None:
    outside.reply = says("You have 20 [1].")
    link = why(assistant, chat(assistant, QUESTION)[-1])
    page = explain(assistant, link)
    assert failed_step(page) == 4
    assert "was given this passage as number 1 of 1" in page
    assert "Choose a stronger answer model" in page
    outside.reply = says("NO_ANSWER")
    assert failed_step(explain(assistant, why(assistant, chat(assistant, QUESTION)[-1]))) == 4


def test_reasons_why_text_was_not_available(assistant: TestClient) -> None:
    link = why(assistant, chat(assistant, QUESTION)[-1])
    # An edited passage is not the one that the model saw.
    assistant.post("/passages/1", data={"action": "save", "text": "26 vacation days a year"})
    page = explain(assistant, link, "26 vacation days a year")
    assert failed_step(page) == 1
    assert "added or changed after this answer" in page

    assistant.post("/passages/1", data={"action": "disable"})
    off = why(assistant, chat(assistant, QUESTION)[-1])
    page = explain(assistant, off, "26 vacation days a year")
    assert failed_step(page) == 1
    assert "The passage is turned off" in page

    assistant.post("/documents/1/state", data={"action": "disable"})
    page = explain(assistant, off, "26 vacation days a year")
    assert failed_step(page) == 1
    assert "The file “leave.txt” is turned off" in page

    assistant.post("/knowledge", data={"name": "Travel"})
    files = {"files": ("travel.txt", b"Trains are booked by the front desk.")}
    assistant.post("/knowledge/2/files", files=files)
    wait_for_files(assistant, 2)
    page = explain(assistant, off, "The front desk books trains")
    assert failed_step(page) == 1
    assert "in the knowledge base “Travel”, which this assistant does not use" in page


def test_missing_text_names_files_that_could_not_be_read(assistant: TestClient) -> None:
    upload(assistant, "broken.pdf", b"%PDF-1.7 nothing")
    link = why(assistant, chat(assistant, QUESTION)[-1])
    page = explain(assistant, link, "The front desk books trains")
    assert "broken.pdf: " in page
    assert 'href="/documents/2"' in page


def test_passage_that_the_index_lost(assistant: TestClient, db: Connection) -> None:
    db.execute("UPDATE chunk SET point_id = '00000000-0000-0000-0000-000000000000'")
    page = explain(assistant, why(assistant, chat(assistant, QUESTION)[-1]))
    assert failed_step(page) == 2
    assert "The search index does not have it. Process the file again." in page


def test_another_passage_can_be_followed(assistant: TestClient) -> None:
    upload(assistant, "old.txt", b"In 2019 it was 25 vacation days a year for some.")
    link = why(assistant, chat(assistant, QUESTION)[-1])
    page = explain(assistant, link)
    [other] = re.findall(r'form="why" name="passage" value="(\d+)"', page)
    chosen = page.split("The passage with the answer")[1]
    page = explain(assistant, link, passage=other)
    now = page.split("The passage with the answer")[1]
    assert f'href="/passages/{other}"' in now.split("not the right passage")[0]
    assert f'href="/passages/{other}"' not in chosen.split("not the right passage")[0]


def test_follow_up_shows_what_was_searched_for(assistant: TestClient, outside: Outside) -> None:
    token = chat(assistant, QUESTION)[-1]["conversation"]

    def reply(request: httpx.Request) -> httpx.Response:
        if "Rewrite the last question" in request.content.decode():
            return httpx.Response(200, text=chat_events("How many vacation days a year?"))
        return openrouter(request)

    outside.reply = reply
    link = why(assistant, chat(assistant, "And a year?", token)[-1])
    page = assistant.get(link).text
    assert "Searched for: How many vacation days a year?" in page
    assert f"/assistants/1?conversation={token}" in page


def test_wrong_test_answer_is_explained_at_once(assistant: TestClient, outside: Outside) -> None:
    outside.reply = Model("You have 20 [1].")
    # Another file has the same words, but the test names the right one.
    upload(assistant, "copy.txt", LEAVE)
    add(assistant, expected=EXPECTED)
    assert "Why is this answer bad?" in run(assistant)
    [link] = re.findall(r'href="([^"]+/why)"', assistant.get("/assistants/1/tests/runs/1").text)
    outside.requests.clear()
    page = assistant.get(link).text
    assert failed_step(page) == 4
    assert "leave.txt" in page.split("The passage with the answer")[1].split("</p>")[0]
    assert outside.requests == []
    outside.reply = Model("You have 25 vacation days a year [1].")
    assert "Why is this answer bad?" not in run(assistant)


def test_answer_from_before_searches_were_recorded(assistant: TestClient, db: Connection) -> None:
    link = why(assistant, chat(assistant, QUESTION)[-1])
    db.execute("DELETE FROM answer_search")
    for page in (assistant.get(link).text, explain(assistant, link)):
        assert "Ask the question again" in page
        assert "<textarea" not in page


@pytest.mark.parametrize("expected", ["", " ", "it is", "x " * 3000])
def test_unusable_expected_answers_are_explained(assistant: TestClient, expected: str) -> None:
    link = why(assistant, chat(assistant, QUESTION)[-1])
    response = assistant.post(link, data={"expected": expected})
    assert response.status_code == 400
    assert 'role="alert"' in response.text


def test_explanations_are_private(assistant: TestClient, outside: Outside) -> None:
    last = chat(assistant, QUESTION)[-1]
    link = why(assistant, last)
    assert assistant.get(link).status_code == 200
    assistant.post("/assistants/new", data=FORM | {"name": "Other"})
    assert assistant.get(link.replace("/assistants/1/", "/assistants/2/")).status_code == 404
    assert assistant.get("/assistants/1/tests/results/9/why").status_code == 404
    preview = assistant.post("/assistants/1/chat", data={"question": QUESTION, "preview": "1"})
    assert "/why" not in json.loads(preview.text.splitlines()[-1])["html"]
    assistant.post("/logout")
    assert assistant.get(link).status_code == 303
    assert assistant.post(link, data={"expected": EXPECTED}).status_code == 303


def test_steps_are_named(assistant: TestClient) -> None:
    text = words(explain(assistant, why(assistant, chat(assistant, QUESTION)[-1])))
    assert all(step.replace("'", "&#39;") in text for step in ALL_STEPS)
