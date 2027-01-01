import base64
import json
import re
import time
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from tests.conftest import FORM, LEAVE, Outside, chat_events, openrouter, stored_data

PAGE = "/models/langfuse"
SECRET = "sk-lf-1234567890-valid"
KEYS = {"host": "https://langfuse.test", "public_key": "pk-lf-1", "secret_key": SECRET}
SIGN_IN = "Basic " + base64.b64encode(f"pk-lf-1:{SECRET}".encode()).decode()


def langfuse(request: httpx.Request) -> httpx.Response:
    if request.url.host != "langfuse.test":
        return openrouter(request)
    if request.headers["authorization"] != SIGN_IN:
        return httpx.Response(401)
    if request.url.path == "/api/public/projects":
        return httpx.Response(200, json={"data": [{"id": "p1", "name": "HR"}]})
    assert request.url.path == "/api/public/otel/v1/traces"
    assert request.headers["x-langfuse-ingestion-version"] == "4"
    return httpx.Response(200, json={})


@pytest.fixture
def traced(assistant: TestClient, outside: Outside) -> TestClient:
    outside.reply = langfuse
    assert assistant.post(PAGE, data=KEYS).status_code == 303
    return assistant


def ask(client: TestClient, question: str, conversation: str = "") -> dict[str, Any]:
    form = {"question": question, "conversation": conversation}
    lines = client.post("/assistants/1/chat", data=form).text.splitlines()
    last: dict[str, Any] = json.loads(lines[-1])
    return last


def spans(outside: Outside, count: int = 1) -> list[dict[str, Any]]:
    """Wait for this many traces and return the steps of the last one, with simple attributes."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        sent = [r for r in outside.requests if r.url.path.endswith("/otel/v1/traces")]
        if len(sent) >= count:
            break
        time.sleep(0.02)
    [resource] = json.loads(sent[count - 1].content)["resourceSpans"]
    [scope] = resource["scopeSpans"]
    found: list[dict[str, Any]] = scope["spans"]
    for span in found:
        span["attributes"] = {
            item["key"].removeprefix("langfuse."): item["value"]["stringValue"]
            for item in span["attributes"]
        }
    return found


def test_question_is_sent_with_passages_answer_models_and_times(
    traced: TestClient, outside: Outside
) -> None:
    token = ask(traced, "How many vacation days?")["conversation"]
    steps = {span["name"]: span for span in spans(outside)}
    whole, search = steps["HR helper"], steps["Search"]
    assert list(steps) == [
        "HR helper",
        "Search",
        "Embedding model",
        "Ranking model",
        "Answer model",
    ]
    assert "parentSpanId" not in whole
    parents = [steps[name]["parentSpanId"] for name in list(steps)[1:]]
    assert parents == [whole["spanId"], search["spanId"], search["spanId"], whole["spanId"]]

    assert whole["attributes"]["observation.input"] == "How many vacation days?"
    assert whole["attributes"]["observation.output"] == "Yes [1]."
    [passage] = json.loads(search["attributes"]["observation.output"])
    assert (passage["document"], passage["text"]) == ("leave.txt", LEAVE.decode())
    models = [steps[f"{kind} model"]["attributes"] for kind in ("Embedding", "Ranking", "Answer")]
    names = [attributes["observation.model.name"] for attributes in models]
    assert names == ["acme/embed", "acme/rank", "acme/chat"]
    sent = json.loads(models[2]["observation.input"])
    assert LEAVE.decode() in sent[0]["content"]
    assert json.loads(models[2]["observation.model.parameters"]) == {"temperature": 0.1}
    assert re.fullmatch(r"\d{4}-.*Z", models[2]["observation.completion_start_time"])

    for span in steps.values():
        assert int(whole["startTimeUnixNano"]) <= int(span["startTimeUnixNano"])
        assert int(span["startTimeUnixNano"]) <= int(span["endTimeUnixNano"])
        assert re.fullmatch("[0-9a-f]{32}", span["traceId"])
        assert re.fullmatch("[0-9a-f]{16}", span["spanId"])
        assert span["attributes"]["session.id"] == "conversation-1"
        assert span["attributes"]["trace.metadata.channel"] == "dashboard"
        assert span["attributes"]["trace.metadata.unanswered"] == "no"
    assert token not in json.dumps(steps)


def test_follow_up_belongs_to_the_same_conversation(traced: TestClient, outside: Outside) -> None:
    token = ask(traced, "How many vacation days?")["conversation"]
    ask(traced, "And vacation days for managers?", token)
    steps = spans(outside, 2)
    assert steps[0]["attributes"]["session.id"] == "conversation-1"
    # The model first rewrites the question, here to its fixed answer, which finds nothing.
    names = ["HR helper", "Answer model", "Search", "Embedding model", "Ranking model"]
    assert [step["name"] for step in steps] == names
    assert steps[2]["attributes"]["observation.input"] == "Yes [1]."
    assert steps[0]["attributes"]["trace.metadata.unanswered"] == "yes"


def test_failed_answer_is_sent_with_its_reason(traced: TestClient, outside: Outside) -> None:
    outside.reply = lambda r: (
        httpx.Response(503) if r.url.path.endswith("/completions") else langfuse(r)
    )
    assert "HTTP 503" in ask(traced, "How many vacation days?")["error"]
    whole, *_, last = spans(outside)
    for step in (whole, last):
        assert step["status"]["code"] == 2
        assert step["attributes"]["observation.level"] == "ERROR"
        assert "HTTP 503" in step["attributes"]["observation.status_message"]


@pytest.mark.parametrize("problem", ["slow", "down"])
def test_answers_do_not_depend_on_langfuse(
    traced: TestClient, outside: Outside, problem: str
) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.host != "langfuse.test":
            return openrouter(request)
        if problem == "slow":
            time.sleep(1)
        raise httpx.ConnectError("down", request=request)

    outside.reply = reply
    started = time.monotonic()
    assert "html" in ask(traced, "How many vacation days?")
    if problem == "slow":
        assert time.monotonic() - started < 1
        return
    spans(outside)
    deadline = time.monotonic() + 5
    while "could not be sent" not in traced.get(PAGE).text:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert "Langfuse could not be reached" in traced.get(PAGE).text


def test_nothing_is_sent_unless_connected(assistant: TestClient, outside: Outside) -> None:
    outside.reply = langfuse
    ask(assistant, "How many vacation days?")
    assistant.post(PAGE, data=KEYS)
    ask(assistant, "How many vacation days?")
    spans(outside)
    assert assistant.post(f"{PAGE}/delete").status_code == 303
    outside.requests.clear()
    ask(assistant, "How many vacation days?")
    time.sleep(0.2)
    assert "langfuse.test" not in {request.url.host for request in outside.requests}


def test_every_channel_is_sent(traced: TestClient, outside: Outside) -> None:
    traced.post("/assistants/1/publish/state", data={"action": "publish"})
    page = traced.get("/assistants/1/publish").text
    found = re.search(r"/chat/([\w-]+)", page)
    assert found
    traced.post(f"/chat/{found[1]}", data={"question": "How many vacation days?"})
    assert spans(outside)[0]["attributes"]["trace.metadata.channel"] == "web"


def test_visitor_who_leaves_early_is_recorded(traced: TestClient, outside: Outside) -> None:
    from ragitup.assistants import service, store
    from ragitup.db import generation

    app: Any = traced.app
    outside.reply = lambda r: (
        httpx.Response(200, text=chat_events("Yes ", "you ", "do."))
        if r.url.path.endswith("/completions")
        else langfuse(r)
    )
    with app.state.database.connection() as db:
        row = store.get_assistant(db, 1)
        assert row is not None
        started = generation(db)
        question = "How many vacation days?"
        answer: Any = service.ask(db, app.state.tools, started, row, "web", None, question)
    # The space waits, because it belongs to a source number that may follow.
    assert next(answer) == "Yes"
    answer.close()
    whole, *_, last = spans(outside)
    assert last["attributes"]["observation.output"] == "Yes "
    for step in (whole, last):
        assert "visitor left" in step["attributes"]["observation.status_message"]


def test_wrong_keys_are_explained_and_not_saved(admin: TestClient, outside: Outside) -> None:
    outside.reply = langfuse
    response = admin.post(PAGE, data={**KEYS, "secret_key": "sk-lf-wrong"})
    assert response.status_code == 400
    assert "did not accept these keys" in response.text
    assert "sk-lf-wrong" not in response.text
    assert "Disconnect" not in admin.get(PAGE).text
    assert admin.post(f"{PAGE}/test").status_code == 404


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (httpx.Response(404), "older than 3.22"),
        (httpx.Response(500), "HTTP 500"),
        (httpx.Response(200, text="<html>"), "No Langfuse project"),
        (httpx.Response(200, json={"data": []}), "No Langfuse project"),
    ],
)
def test_other_problems_are_explained(
    admin: TestClient, outside: Outside, reply: httpx.Response, message: str
) -> None:
    outside.reply = lambda request: reply
    assert message in admin.post(PAGE, data=KEYS).text


def test_secret_key_is_kept_masked_and_encrypted(traced: TestClient, config: Config) -> None:
    page = traced.get(PAGE).text
    assert "sk-l********alid" in page
    assert SECRET not in page
    assert SECRET.encode() not in stored_data(config)
    assert "“HR” works" in traced.post(f"{PAGE}/test").text
    unchanged = {**KEYS, "secret_key": ""}
    assert traced.post(PAGE, data=unchanged).status_code == 303
    moved = {**unchanged, "host": "https://elsewhere.test"}
    assert "Enter the secret key again" in traced.post(PAGE, data=moved).text


def test_settings_need_an_account(visitor: TestClient) -> None:
    assert visitor.get(PAGE).status_code == 303
    assert visitor.post(PAGE, data=KEYS).status_code == 303
    assert FORM["name"] not in visitor.get(PAGE).text
