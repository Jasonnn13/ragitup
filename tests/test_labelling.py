import json

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.knowledge import labelling
from tests.conftest import Outside, upload, wait_for_files
from tests.test_enriching import asked, writes
from tests.test_labels import DEPARTMENT, add, give, tags

REPLY = "Department: hr\nValid until: 2027-01-31\nAuthor: Ada Lind"
TEXT = b"Leave policy of the HR team, by Ada Lind. It ends on 31 January 2027."


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(labelling, "RETRY_DELAYS", (0, 0))


@pytest.fixture
def writing(builder: TestClient, outside: Outside) -> TestClient:
    """The model fills in Department (1), Valid until (2) and Author (3), but not Room (4)."""
    add(builder, 1, **DEPARTMENT, written="on", description="Who is\nresponsible")
    add(builder, name="Valid until", kind="date", written="on")
    add(builder, name="Author", kind="text", written="on")
    add(builder, name="Room", kind="number")
    outside.reply = writes(lambda text: REPLY)
    return builder


def sent(outside: Outside) -> list[str]:
    [request] = [item for item in outside.requests if item.url.path.endswith("/chat/completions")]
    return [message["content"] for message in json.loads(request.content)["messages"]]


def again(client: TestClient) -> str:
    client.post("/documents/1/process")
    return wait_for_files(client)


def test_model_fills_in_labels(writing: TestClient, outside: Outside) -> None:
    page = upload(writing, "leave.txt", TEXT)
    assert "Ready" in page
    assert tags(writing) == ["Author: Ada Lind", "Department: HR", "Valid until: 2027-01-31"]
    instructions, document = sent(outside)
    assert "- Department: one of HR | Finance (Who is responsible)" in instructions
    assert "Room" not in instructions
    assert TEXT.decode() in document
    assert writing.get("/documents/1").text.count("Written by the answer model") == 3


def test_nothing_is_asked_without_such_labels(builder: TestClient, outside: Outside) -> None:
    add(builder, 1, **DEPARTMENT)
    upload(builder, "leave.txt", TEXT)
    assert asked(outside) == 0


def test_only_the_start_of_a_long_file_is_sent(writing: TestClient, outside: Outside) -> None:
    upload(writing, "long.txt", b"Start.\n" + b"More words.\n" * 2000 + b"The end.")
    assert len(sent(outside)[1]) < labelling.MAX_TEXT + 200


def test_choices_of_people_stay(writing: TestClient, outside: Outside) -> None:
    upload(writing, "leave.txt", TEXT)
    # An unchanged value is still the model's. A removed one is a person's choice.
    give(writing, 1, _1="Finance", _2="2027-01-31", _3="")
    outside.reply = writes(lambda text: "Department: HR\nValid until: 2028-01-01\nAuthor: Bo")
    again(writing)
    assert tags(writing) == ["Department: Finance", "Valid until: 2028-01-01"]
    outside.requests.clear()
    give(writing, 1, _2="2029-01-01")
    again(writing)
    assert asked(outside) == 0


def test_values_that_do_not_fit_are_left_out(writing: TestClient, outside: Outside) -> None:
    outside.reply = writes(
        lambda text: "Here you go:\n- **Department**: Sales\n* Valid until: soon\nAuthor: N/A"
    )
    assert "Ready" in upload(writing, "leave.txt", TEXT)
    assert tags(writing) == []


def test_old_values_go_when_the_new_text_has_none(writing: TestClient, outside: Outside) -> None:
    upload(writing, "leave.txt", TEXT)
    outside.reply = writes(lambda text: "Department: \nValid until:\nAuthor: Ada Lind")
    again(writing)
    assert tags(writing) == ["Author: Ada Lind"]


@pytest.mark.parametrize(
    ("reply", "requests", "problem"),
    [
        (httpx.Response(429, json={"error": {"message": "Slow down"}}), 3, "did not fill in"),
        (httpx.Response(402, json={"error": {"message": "Pay"}}), 1, "did not fill in"),
        ("I cannot help with that.", 1, "did not reply as it was told"),
    ],
)
def test_file_is_ready_also_if_the_model_fails(
    writing: TestClient,
    outside: Outside,
    reply: httpx.Response | str,
    requests: int,
    problem: str,
) -> None:
    upload(writing, "leave.txt", TEXT)
    outside.requests.clear()
    outside.reply = writes(lambda text: reply)
    page = again(writing)
    assert "Ready" in page
    assert problem in page
    assert asked(outside) == requests
    # What was known before is better than nothing.
    assert len(tags(writing)) == 3


def test_problem_with_the_embedding_model_does_not_repeat_the_request(
    writing: TestClient, outside: Outside
) -> None:
    answer = writes(lambda text: REPLY)

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(400, json={"error": {"message": "No"}})
        response: httpx.Response = answer(request)
        return response

    outside.reply = reply
    assert "Failed" in upload(writing, "leave.txt", TEXT)
    assert asked(outside) == 0
