import json
import re
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.knowledge import asking, enriching
from ragitup.knowledge.enriching import read_extras
from ragitup.knowledge.store import Extras
from tests.conftest import Outside, ask, chat_events, openrouter, passages, upload, wait_for_files
from tests.test_knowledge import RULES, SETTINGS, chunk_ids

# None of these words are in the file.
REPLY = "Keywords: money back, reimbursement\nQuestion: When do customers receive cash?\nSummary: x"
WRITE = {"write_keywords": "5", "write_questions": "1", "write_summary": "on"}
ROWS = "\n".join(f"Room {n:02} belongs to team {n:02}." for n in range(80)).encode()


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asking, "RETRY_DELAYS", (0, 0))


def writes(reply: Callable[[str], httpx.Response | str]) -> Callable[[httpx.Request], Any]:
    """An OpenRouter whose answer model gives this reply to a passage."""

    def answer(request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/chat/completions"):
            return openrouter(request)
        result = reply(json.loads(request.content)["messages"][-1]["content"])
        return httpx.Response(200, text=chat_events(result)) if isinstance(result, str) else result

    return answer


def asked(outside: Outside) -> int:
    return sum(request.url.path.endswith("/chat/completions") for request in outside.requests)


def save(client: TestClient, **settings: str) -> None:
    response = client.post("/knowledge/1/settings", data=SETTINGS | settings)
    assert response.status_code == 303


def process_again(client: TestClient) -> str:
    client.post("/documents/1/process")
    return wait_for_files(client)


def test_nothing_is_written_unless_it_is_turned_on(builder: TestClient, outside: Outside) -> None:
    upload(builder, "rules.txt", RULES)
    assert asked(outside) == 0
    assert "answer model gets one request" not in builder.get("/knowledge/1").text


@pytest.mark.parametrize("question", ["reimbursement", "customers receive cash"])
def test_a_passage_is_found_by_what_was_written(
    builder: TestClient, outside: Outside, question: str
) -> None:
    save(builder, **WRITE)
    outside.reply = writes(lambda passage: REPLY)
    upload(builder, "rules.txt", RULES)
    assert asked(outside) == 1
    # The answer model only gets the text of the file.
    assert passages(ask(builder, question)) == [RULES.decode()]
    page = builder.get("/documents/1").text
    assert "Keywords: money back, reimbursement" in page
    assert "Questions: When do customers receive cash?" in page


def test_the_same_text_is_never_paid_twice(builder: TestClient, outside: Outside) -> None:
    save(builder, **WRITE)
    outside.reply = writes(lambda passage: REPLY)
    upload(builder, "rules.txt", RULES)
    assert "Ready" in process_again(builder)
    assert asked(outside) == 1
    assert "reimbursement" in builder.get("/documents/1").text
    save(builder, **WRITE | {"write_questions": "2"})
    process_again(builder)
    assert asked(outside) == 2


def test_what_was_written_can_be_changed_without_a_request(
    builder: TestClient, outside: Outside
) -> None:
    save(builder, **WRITE)
    outside.reply = writes(lambda passage: REPLY)
    upload(builder, "rules.txt", RULES)
    path = f"/passages/{chunk_ids(builder)[0]}"
    form = {"action": "save", "text": RULES.decode(), "questions": "Any parking?\n\n Lunch menu? "}
    assert builder.post(path, data=form).status_code == 303
    assert asked(outside) == 1
    assert len(passages(ask(builder, "parking"))) == len(passages(ask(builder, "lunch menu"))) == 1
    assert passages(ask(builder, "reimbursement")) == []
    response = builder.post(path, data=form | {"questions": "x" * 301})
    assert response.status_code == 400
    assert "x" * 301 in response.text


def test_only_missing_passages_are_asked_again(builder: TestClient, outside: Outside) -> None:
    save(builder, write_keywords="5")
    bad = httpx.Response(400, json={"error": {"message": "No."}})
    outside.reply = writes(lambda passage: bad if "Room 03" in passage else REPLY)
    page = upload(builder, "rooms.txt", ROWS)
    total = len(chunk_ids(builder))
    assert total > 8
    assert "Ready" in page
    assert f"missing for 1 of {total} passages" in page
    assert asked(outside) == total
    outside.reply = writes(lambda passage: REPLY)
    assert "missing" not in process_again(builder)
    assert asked(outside) == total + 1


@pytest.mark.parametrize(
    ("reply", "requests"),
    [
        # Tried again twice, then the other passages are not sent.
        (lambda passage: httpx.Response(429, json={"error": {"message": "Slow down."}}), 12),
        # Trying again does not help, so two groups are enough to know.
        (lambda passage: "I cannot help with that.", None),
    ],
)
def test_a_failing_model_is_not_asked_for_every_passage(
    builder: TestClient, outside: Outside, reply: Callable[[str], Any], requests: int | None
) -> None:
    save(builder, write_keywords="5")
    outside.reply = writes(reply)
    page = upload(builder, "rooms.txt", ROWS)
    total = len(chunk_ids(builder))
    assert total > 8
    assert f"missing for {total} of {total} passages" in page
    assert asked(outside) == (requests or 8)
    assert passages(ask(builder, "room team"))


def test_a_very_long_file_is_not_sent(
    builder: TestClient, outside: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(enriching, "MAX_PASSAGES", 2)
    save(builder, write_keywords="5")
    page = upload(builder, "rooms.txt", ROWS)
    assert "Ready" in page
    assert "only written for files with up to 2 passages" in page
    assert asked(outside) == 0


def test_the_number_of_requests_is_shown_first(builder: TestClient) -> None:
    upload(builder, "rooms.txt", ROWS)
    total = len(chunk_ids(builder))
    save(builder, write_keywords="5")
    page = re.sub(r"\s+", " ", builder.get("/knowledge/1/settings").text)
    assert f"It sends about {total} request" in page
    assert "one request for each passage" in builder.get("/knowledge/1").text


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("Keywords: a, b\nQuestion: C?\nSummary: D.", Extras("a, b", "C?", "D.")),
        ("**Question 1:** A?\n**Question 2:** B?\nQuestion: C?", Extras(questions="A?\nB?")),
        ("Questions:\n1. A?\n2. B?\n\nSummary:\nOne.\nTwo.", Extras("", "A?\nB?", "One. Two.")),
        ("Here you go!\nKeywords:\n- a\n- b", Extras("a, b")),
        ("Question: " + "x" * 400, Extras(questions="x" * 300)),
        ("Keywords:", None),
        ("I cannot help with that.", None),
    ],
)
def test_reading_a_reply(reply: str, expected: Extras | None) -> None:
    assert read_extras(reply, questions=2) == expected
