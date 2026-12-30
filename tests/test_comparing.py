"""Several answer models beside each other, and runs of the tests with another model."""

import json
import re
import threading
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.assistants import comparing
from ragitup.assistants.comparing import Compared
from ragitup.assistants.store import get_assistant
from tests.conftest import FORM, Outside, chat_events, join, openrouter
from tests.test_assistants import chat_requests
from tests.test_testing import TEST, TESTS, add, run, words

PAGE = "/assistants/1/compare"
QUESTION = "How many vacation days?"
NAMES = ["1:acme/chat", "1:acme/small", "1:acme/large"]


class Several:
    """OpenRouter with three answer models. Tests replace what one of them does."""

    def __init__(self) -> None:
        self.models: dict[str, Callable[[], httpx.Response]] = {
            "acme/chat": lambda: says("25 days [1].", 1200, 34),
            "acme/small": lambda: says("I think 25 [1]."),
            "acme/large": lambda: says("NO_ANSWER"),
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/models") and request.url.params["output_modalities"] == "text":
            listed = [{"id": name, "name": name.title()} for name in self.models]
            return httpx.Response(200, json={"data": listed})
        if path.endswith("/chat/completions"):
            sent = json.loads(request.content)
            if "<given_answer>" in (text := sent["messages"][-1]["content"]):
                expected, given = re.findall(r"_answer>\n(.*?)\n</", text, re.DOTALL)
                return says("CORRECT" if expected in given else "WRONG")
            return self.models[sent["model"]]()
        return openrouter(request)


def says(text: str, read: int = 0, written: int = 0) -> httpx.Response:
    used = {"choices": [], "usage": {"prompt_tokens": read, "completion_tokens": written}}
    counted = f"data: {json.dumps(used)}\n\n" if read else ""
    return httpx.Response(200, text=counted + chat_events(*text.partition(" ")))


@pytest.fixture
def several(outside: Outside) -> Several:
    outside.reply = several = Several()
    return several


def compare(
    client: TestClient, *models: str, question: str = QUESTION, assistant: int = 1
) -> list[dict[str, Any]]:
    form = {"question": question, "model": list(models)}
    response = client.post(f"/assistants/{assistant}/compare", data=form)
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines()]


def ends(lines: list[dict[str, Any]]) -> dict[int, str]:
    """Return how the answer of each model is shown at the end."""
    return {line["model"]: line["html"] for line in lines if "html" in line}


def test_page_offers_all_models_and_starts_with_the_own_one(
    assistant: TestClient, several: Several
) -> None:
    page = assistant.get(PAGE).text
    assert page.count('<option value="1:acme/small">') == 3
    assert page.count('<option value="1:acme/chat" selected>') == 1
    assert f'href="{PAGE}"' in assistant.get("/assistants/1").text


def test_all_models_answer_from_the_same_passages(
    assistant: TestClient, outside: Outside, several: Several
) -> None:
    outside.requests.clear()
    lines = compare(assistant, *NAMES)
    shown = ends(lines)
    assert "25 days" in shown[0]
    assert "I think 25" in shown[1]
    # A model without an answer gives the set reply, as in the chat.
    assert "could not find an answer" in shown[2]
    assert "Found no answer." in shown[2]
    assert "leave.txt" in shown[0]
    assert "leave.txt" in shown[1]
    pieces = "".join(line["text"] for line in lines if line["model"] == 1 and "text" in line)
    assert pieces == "I think 25 [1]."

    sent = chat_requests(outside)
    assert sorted(item["model"] for item in sent) == ["acme/chat", "acme/large", "acme/small"]
    assert sent[0]["messages"] == sent[1]["messages"] == sent[2]["messages"]
    assert "25 vacation days" in sent[0]["messages"][0]["content"]
    assert {item["temperature"] for item in sent} == {0.1}
    searches = [item for item in outside.requests if item.url.path.endswith("/embeddings")]
    assert len(searches) == 1


def test_every_citation_opens_the_passage_of_its_own_answer(
    assistant: TestClient, several: Several
) -> None:
    page = "".join(html for _ in range(2) for html in ends(compare(assistant, *NAMES)).values())
    ids = re.findall(r'id="(source-[^"]+)"', page)
    assert len(ids) == len(set(ids)) == 4
    assert re.findall(r'class="cite" href="#([^"]+)"', page) == ids


def test_time_and_tokens_are_shown_if_known(assistant: TestClient, several: Several) -> None:
    shown = ends(compare(assistant, *NAMES))
    assert re.search(r"\d+\.\d seconds, 1,200 tokens read and 34 written", shown[0])
    assert re.search(r"\d+\.\d seconds</p>", shown[1])


def test_failing_model_does_not_stop_the_others(assistant: TestClient, several: Several) -> None:
    several.models["acme/chat"] = lambda: httpx.Response(503)
    several.models["acme/large"] = lambda: httpx.Response(200, text="data: broken\n\n")
    shown = ends(compare(assistant, *NAMES))
    assert "HTTP 503" in shown[0]
    assert "I think 25" in shown[1]
    assert "could not be read" in shown[2]
    assert "Use this model" not in shown[0]


def test_slow_model_does_not_hold_up_the_others(assistant: TestClient, several: Several) -> None:
    others_done = threading.Event()

    def slow() -> httpx.Response:
        assert others_done.wait(10)
        return says("Late [1].")

    several.models["acme/chat"] = slow
    state = assistant.app.state  # type: ignore[attr-defined]
    done = []
    # The test client reads an answer only when it is complete, so this uses the function itself.
    with state.database.connection() as db:
        row = get_assistant(db, 1)
        assert row is not None
        for number, item in comparing.compare(db, state.tools, row, QUESTION, NAMES):
            if isinstance(item, Compared):
                done.append(number)
            if len(done) == 2:
                others_done.set()
    assert sorted(done[:2]) == [1, 2]
    assert done[2:] == [0]


def test_nothing_changes_until_a_model_is_chosen(
    assistant: TestClient, outside: Outside, several: Several
) -> None:
    before = assistant.get("/assistants/1/settings").text
    shown = ends(compare(assistant, *NAMES))
    assert assistant.get("/assistants/1/settings").text == before
    assert "No questions yet" in assistant.get("/assistants/1/questions").text
    assert "Used by this assistant" in shown[0]
    assert "Use this model" in shown[1]

    assert assistant.post("/assistants/1/model", data={"model": NAMES[1]}).status_code == 204
    settings = assistant.get("/assistants/1/settings").text
    assert '<option value="1:acme/small" selected>' in settings
    assert "Used by this assistant" in ends(compare(assistant, *NAMES))[1]
    outside.requests.clear()
    assistant.post("/assistants/1/chat", data={"question": QUESTION})
    assert [item["model"] for item in chat_requests(outside)] == ["acme/small"]


@pytest.mark.parametrize("model", ["", "acme/chat", "1:acme/embed", "1:other", "9:acme/chat"])
def test_only_an_offered_model_can_be_chosen(
    assistant: TestClient, several: Several, model: str
) -> None:
    before = assistant.get("/assistants/1/settings").text
    response = assistant.post("/assistants/1/model", data={"model": model})
    assert response.status_code == 400
    assert response.text
    assert assistant.get("/assistants/1/settings").text == before


@pytest.mark.parametrize(
    "models", [[], NAMES[:1], ["", NAMES[0]], [NAMES[0]] * 2, [*NAMES, "1:acme/more"]]
)
def test_two_or_three_different_models_are_needed(
    assistant: TestClient, outside: Outside, several: Several, models: list[str]
) -> None:
    outside.requests.clear()
    assert compare(assistant, *models) == [{"error": "Choose two or three different models."}]
    assert outside.requests == []


def test_question_is_checked(assistant: TestClient, several: Several) -> None:
    [line] = compare(assistant, *NAMES, question=" ")
    assert "Enter a question" in line["error"]


def test_failed_search_is_one_error(
    assistant: TestClient, outside: Outside, several: Several
) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503) if "embeddings" in request.url.path else several(request)

    outside.reply = reply
    [line] = compare(assistant, *NAMES)
    assert "HTTP 503" in line["error"]


def test_private_assistant_stays_closed(assistant: TestClient, several: Several) -> None:
    other = join(assistant, "bob")
    assert other.get(PAGE).status_code == 404
    assert other.post(PAGE, data={"question": QUESTION, "model": NAMES}).status_code == 404
    assert other.post("/assistants/1/model", data={"model": NAMES[1]}).status_code == 404


def test_page_without_an_answer_says_why(assistant: TestClient, outside: Outside) -> None:
    outside.reply = lambda request: httpx.Response(503)
    assert "HTTP 503" in assistant.get(PAGE).text


def test_tests_run_with_another_model(
    assistant: TestClient, outside: Outside, several: Several
) -> None:
    several.models["acme/small"] = lambda: says("30 days [1].")
    add(assistant)
    assert "1:acme/small" not in assistant.get(TESTS).text
    field = assistant.get(f"{TESTS}/models").text
    assert '<option value="1:acme/small">' in field
    assert "As the assistant: acme/chat (OpenRouter)" in field

    page = run(assistant)
    assert "acme/chat (OpenRouter)" in page
    assert "1 of 1 answers correct" in page
    outside.requests.clear()
    page = run(assistant, llm="1:acme/small")
    assert "acme/small (OpenRouter)" in page
    assert "0 of 1 answers correct" in page
    # The answer is from the chosen model, and the assistant's own one still judges.
    assert [item["model"] for item in chat_requests(outside)] == ["acme/small", "acme/chat"]
    assert '"1:acme/small" selected' not in assistant.get("/assistants/1/settings").text
    grid = words(assistant.get(TESTS).text)
    assert "small" in grid.split("Question")[-1]


@pytest.mark.parametrize("model", ["1:acme/embed", "9:acme/chat", "acme/chat"])
def test_tests_run_only_with_an_offered_model(
    assistant: TestClient, several: Several, model: str
) -> None:
    add(assistant)
    response = assistant.post(f"{TESTS}/runs", data={"llm": model})
    assert response.status_code == 400
    assert 'role="alert"' in response.text
    assert "/runs/1" not in assistant.get(TESTS).text


def test_two_runs_next_to_each_other(
    assistant: TestClient, outside: Outside, several: Several
) -> None:
    several.models["acme/small"] = lambda: says("30 days [1].")
    add(assistant, question="Same in both?", expected="days")
    add(assistant)
    add(assistant, question="Changed later?")
    run(assistant)
    run(assistant, llm=NAMES[1])
    assert assistant.post(f"{TESTS}/3", data=TEST | {"question": "Changed?"}).status_code == 303
    add(assistant, question="New?")
    run(assistant)

    assert f'action="{TESTS}/runs/1/compare"' in assistant.get(f"{TESTS}/runs/1").text
    page = words(assistant.get(f"{TESTS}/runs/1/compare?other=2").text)
    assert page.index("acme/chat (OpenRouter)") < page.index("acme/small (OpenRouter)")
    # Where the verdicts differ comes first.
    assert page.index("How many vacation days?") < page.index("Same in both?")
    assert "Correct, the right file was found 25 days. Wrong, the right file was found 30" in page
    assert "in common are shown" not in page
    page = words(assistant.get(f"{TESTS}/runs/2/compare?other=3").text)
    assert "Changed" not in page.split("Expected", 1)[1]
    assert "in common are shown" in page


def test_only_own_runs_can_be_compared(assistant: TestClient, several: Several) -> None:
    assistant.post("/assistants/new", data=FORM | {"name": "Second"})
    add(assistant)
    run(assistant)
    assert assistant.get(f"{TESTS}/runs/1/compare?other=1").status_code == 200
    for path in (f"{TESTS}/runs/1/compare?other=9", "/assistants/2/tests/runs/1/compare?other=1"):
        assert assistant.get(path).status_code == 404
    assert join(assistant, "bob").get(f"{TESTS}/runs/1/compare?other=1").status_code == 404
