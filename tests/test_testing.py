import json
import re
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.db import Connection
from ragitup.testing import tester
from ragitup.testing.judge import read_verdict
from tests.conftest import FORM, Outside, chat_events, openrouter, upload
from tests.test_assistants import change, chat, chat_requests, rate, says

TESTS = "/assistants/1/tests"
TEST = {"question": "How many vacation days?", "expected": "25", "document_name": "leave.txt"}


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tester, "RETRY_DELAYS", (0, 0))


class Model:
    """An answer model whose answers contain a number, and which judges by that number."""

    def __init__(self, answer: str = "You have 25 [1].") -> None:
        self.answer = answer

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/completions"):
            return openrouter(request)
        text = json.loads(request.content)["messages"][-1]["content"]
        if "<given_answer>" not in text:
            return httpx.Response(200, text=chat_events(self.answer))
        expected, given = re.findall(r"_answer>\n(.*?)\n</", text, re.DOTALL)
        verdict = "CORRECT\nSame number." if expected in given else "WRONG\nOther number."
        return httpx.Response(200, text=chat_events(verdict))


def add(client: TestClient, **fields: str) -> None:
    assert client.post(f"{TESTS}/new", data=TEST | fields).status_code == 303


def run(client: TestClient, **choice: str) -> str:
    """Run all tests, wait for the end, and return the page of the latest run."""
    assert client.post(f"{TESTS}/runs", data=choice).status_code == 303
    deadline = time.monotonic() + 15
    while "load delay" in (page := client.get(f"{TESTS}/runs").text):
        assert time.monotonic() < deadline, page
        time.sleep(0.05)
    path = re.findall(r'href="([^"]+/runs/\d+)"', page)[0]
    return words(client.get(path).text)


def words(page: str) -> str:
    """Return the text of a page without tags and line breaks."""
    text = re.sub(r"<[^>]+>", " ", page.split("<main")[-1])
    return re.sub(r"\s+([.,:])", r"\1", " ".join(text.split()))


def test_run_scores_the_answer_and_the_file(assistant: TestClient, outside: Outside) -> None:
    upload(assistant, "travel.txt", b"Trains are booked by the front desk.")
    outside.reply = Model()
    add(assistant)
    add(assistant, expected="30", document_name="")
    add(assistant, document_name="travel.txt")
    page = run(assistant)
    assert "2 of 3 answers correct Right file found for 1 of 2" in page
    assert "Correct. The right file was found: leave.txt" in page
    assert "Wrong Other number." in page
    assert "The right file was not found: travel.txt" in page
    # Tests are not questions that people asked.
    assert "No questions yet" in assistant.get("/assistants/1/questions").text


def test_changed_setting_shows_up_in_the_score(assistant: TestClient, outside: Outside) -> None:
    outside.reply = Model()
    add(assistant)
    assert "1 of 1 answers correct Right file found for 1 of 1" in run(assistant)
    change(assistant, threshold="100")
    page = run(assistant)
    assert "0 of 1 answers correct Right file found for 0 of 1" in page
    assert "Compared with the run before: 1 worse" in page
    change(assistant)
    assert "Compared with the run before: 1 better" in run(assistant)


def test_changed_test_is_not_compared(assistant: TestClient, outside: Outside) -> None:
    outside.reply = Model()
    add(assistant)
    run(assistant)
    assert assistant.post(f"{TESTS}/1", data=TEST | {"expected": "30"}).status_code == 303
    page = run(assistant)
    assert "0 of 1 answers correct" in page
    assert "Compared with" not in page


def test_page_shows_how_many_requests_a_run_sends(assistant: TestClient, outside: Outside) -> None:
    outside.reply = Model()
    for _ in range(3):
        add(assistant)
    shown = "A run sends 6 requests to the answer model and 6 to the models for searching."
    assert shown in words(assistant.get(TESTS).text)
    outside.requests.clear()
    run(assistant)
    assert len(chat_requests(outside)) == 6
    assert len(outside.requests) == 12


def test_help_with_the_question_is_part_of_the_cost(
    assistant: TestClient, outside: Outside
) -> None:
    outside.reply = Model()
    add(assistant)
    change(assistant, find_keywords="on", languages="German")
    assert "A run sends 3 requests to the answer model" in words(assistant.get(TESTS).text)
    outside.requests.clear()
    run(assistant)
    assert len(chat_requests(outside)) == 3


def test_real_question_becomes_a_test(assistant: TestClient, outside: Outside) -> None:
    outside.reply = Model()
    last = chat(assistant, TEST["question"])[-1]
    [link] = re.findall(r'href="([^"]+/tests/new\?message=\d+)"', last["html"])
    page = assistant.get(link).text
    assert ">How many vacation days?</textarea>" in page
    assert ">You have 25.</textarea>" in page
    assert 'value="leave.txt" autocomplete' in page
    # A bad answer is not offered as the expected one.
    rate(assistant, "/assistants/1/chat", last, "-1")
    assert "You have 25" not in assistant.get(link).text
    assert assistant.get(f"{TESTS}/new?message=99").status_code == 404


def test_temporary_problem_is_tried_again(assistant: TestClient, outside: Outside) -> None:
    add(assistant)
    replies = iter([httpx.Response(429), httpx.Response(503)])
    model = Model()

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/completions"):
            return next(replies, None) or model(request)
        return model(request)

    outside.reply = reply
    assert "1 of 1 answers correct" in run(assistant)


def test_run_stops_when_the_provider_is_down(assistant: TestClient, outside: Outside) -> None:
    for _ in range(5):
        add(assistant)
    outside.reply = lambda request: httpx.Response(402)
    page = run(assistant)
    assert "Stopped by a problem" in page
    assert "3 could not be checked." in page
    assert "answers correct" not in page
    assert "no credits left" in page
    assert page.count("Not asked") == 2


def test_unclear_verdict_does_not_count(assistant: TestClient, outside: Outside) -> None:
    outside.reply = says("I like it.")
    add(assistant)
    page = run(assistant)
    assert "1 could not be checked." in page
    assert "did not say whether" in page


def test_run_can_be_stopped_and_continues_after_a_restart(
    assistant: TestClient, outside: Outside, db: Connection
) -> None:
    outside.reply = Model()
    add(assistant)
    # The background work sleeps, so this run waits as if the app had been stopped.
    with db.transaction():
        db.execute("INSERT INTO test_run (assistant_id) VALUES (1)")
        db.execute(
            "INSERT INTO test_result (run_id, test_id, question, expected, document_name)"
            " SELECT 1, id, question, expected, document_name FROM test_question"
        )
    assert "0 of 1 done" in words(assistant.get(TESTS).text)
    # A second run cannot start, but wakes the first one up.
    assert "1 of 1 answers correct" in run(assistant)
    assert assistant.get(f"{TESTS}/runs/2").status_code == 404
    db.execute("UPDATE test_run SET status = 'running'")
    assert assistant.post(f"{TESTS}/runs/1/stop").status_code == 303
    assert "Stopped" in words(assistant.get(f"{TESTS}/runs/1").text)


def test_only_the_last_ten_runs_are_kept(assistant: TestClient, outside: Outside) -> None:
    outside.reply = Model()
    add(assistant)
    for _ in range(11):
        run(assistant)
    page = assistant.get(f"{TESTS}/runs").text
    assert len(set(re.findall(r"/runs/\d+\"", page))) == 10
    assert assistant.get(f"{TESTS}/runs/1").status_code == 404


def test_grid_shows_each_question_in_each_run(assistant: TestClient, outside: Outside) -> None:
    outside.reply = Model()
    add(assistant)
    run(assistant)
    add(assistant, expected="30")
    run(assistant)
    page = assistant.get(TESTS).text
    grid = [words(row) for row in re.findall(r"<tr>.*?</tr>", page, re.DOTALL)]
    assert grid[1] == "How many vacation days? ✓ Correct ✓ Correct"
    assert grid[2] == "How many vacation days? Not part of this run ✕ Wrong"
    assert grid[3] == "Correct 1 of / 1 1 of / 2"
    # A mark leads to its result, and wrong answers come first there.
    [path] = re.findall(r'class="cell wrong" href="([^"]+)"', page)
    address, _, target = path.partition("#")
    results = re.findall(r'<li id="([^"]+)"', assistant.get(address).text)
    assert results[0] == target
    assert len(results) == 2


def test_deleted_test_keeps_its_results(assistant: TestClient, outside: Outside) -> None:
    outside.reply = Model()
    add(assistant)
    run(assistant)
    assert assistant.post(f"{TESTS}/1/delete").status_code == 303
    assert "How many vacation days?" in assistant.get(f"{TESTS}/runs/1").text
    assert "Add the first question" in assistant.get(TESTS).text
    # Without tests there is nothing to run.
    assistant.post(f"{TESTS}/runs")
    assert assistant.get(f"{TESTS}/runs/2").status_code == 404


def test_tests_belong_to_one_assistant(assistant: TestClient, outside: Outside) -> None:
    outside.reply = Model()
    add(assistant)
    run(assistant)
    assistant.post("/assistants/new", data=FORM | {"name": "Other"})
    for path in ("1", "runs/1"):
        assert assistant.get(f"{TESTS}/{path}").status_code == 200
        assert assistant.get(f"/assistants/2/tests/{path}").status_code == 404


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"question": " "}, "Enter a question"),
        ({"expected": ""}, "Enter an expected answer"),
        ({"document_name": "other.pdf"}, "no file with the name"),
    ],
)
def test_bad_tests_are_explained(
    assistant: TestClient, fields: dict[str, str], message: str
) -> None:
    response = assistant.post(f"{TESTS}/new", data=TEST | fields)
    assert response.status_code == 400
    assert message in response.text


@pytest.mark.parametrize(
    ("reply", "verdict"),
    [
        ("CORRECT\nSame facts.", (True, "Same facts.")),
        ("**Wrong**: 25 is missing.", (False, "25 is missing.")),
        ("Let me compare.\n- CORRECT\n- Fine.", (True, "Fine.")),
        ("INCORRECT", (None, "The answer model did not say whether the answer is correct.")),
    ],
)
def test_verdicts_are_read(reply: str, verdict: tuple[bool | None, str]) -> None:
    assert read_verdict(reply) == verdict
