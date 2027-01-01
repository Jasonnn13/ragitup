"""Web search and thorough answers outside the web chat: in chat apps, the API and tests."""

import re
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.publishing import store
from ragitup.publishing.service import RequestLimit, answer_in_chat_app
from tests.conftest import Outside, upload
from tests.test_api import Program, events, new_key
from tests.test_publishing import LOOK, public_id, set_state
from tests.test_testing import TEST, TESTS, add, words
from tests.test_testing import run as run_tests
from tests.test_thorough import (
    QUESTION,
    STAFF,
    TRAVEL,
    Model,
    allow,
    ask,
    follows_the_name,
    requests_of,
)
from tests.test_web_search import KEY, LAW, PAGE, searches

ASKED = [{"role": "user", "content": QUESTION}]
CHAT_APPS = ("discord", "telegram")


@pytest.fixture
def model(outside: Outside) -> Model:
    outside.reply = model = Model()
    model.plan = follows_the_name
    return model


@pytest.fixture
def able(assistant: TestClient, model: Model) -> TestClient:
    """The published assistant with ID 1 may do everything, and has a bot in each chat app."""
    upload(assistant, "travel.txt", TRAVEL)
    upload(assistant, "staff.txt", STAFF)
    assert assistant.post(PAGE, data={"api_key": KEY}).status_code == 303
    assert allow(assistant, allow_web="on").status_code == 303
    assistant.post("/assistants/1/publish", data=LOOK)
    set_state(assistant, "publish")
    state = assistant.app.state  # type: ignore[attr-defined]
    with state.database.connection() as db:
        for channel in CHAT_APPS:
            store.save_bot(db, channel, 1, b"unreadable")
    return assistant


def choose(client: TestClient, channel: str, **choices: str) -> None:
    form = {"action": "save"} | choices
    assert client.post(f"/assistants/1/publish/bots/{channel}", data=form).status_code == 303


def write(client: TestClient, channel: str, question: str = QUESTION) -> str:
    """Return the bot's reply."""
    state = client.app.state  # type: ignore[attr-defined]
    reply = answer_in_chat_app(
        state.database, state.tools, state.request_limit, channel, 1, None, question
    )
    assert reply is not None
    return reply[0]


@pytest.mark.parametrize("channel", CHAT_APPS)
def test_bot_answers_as_its_builder_chose(
    able: TestClient, outside: Outside, model: Model, channel: str
) -> None:
    model.answer = lambda sent: "Jonas Beck [1] [2] [3]."
    # Nothing changes until the builder chooses it for this bot.
    other = next(name for name in CHAT_APPS if name != channel)
    choose(able, other, thorough="1", web="1")
    assert "staff.txt" not in write(able, channel)
    assert requests_of(outside, "plan") == searches(outside) == []

    choose(able, channel, thorough="1", web="1")
    page = able.get("/assistants/1/publish").text
    assert page.count('name="thorough" value="1" aria-describedby="' + channel) == 1
    reply = write(able, channel)
    assert "travel.txt" in reply
    assert "staff.txt" in reply
    assert f"<{LAW['url']}>" in reply
    assert [sent["query"] for sent in searches(outside)] == [QUESTION]


def test_bot_does_only_what_its_assistant_allows(able: TestClient, outside: Outside) -> None:
    choose(able, "discord", thorough="1", web="1")
    allow(able, allow_thorough="", allow_web="")
    assert "Works only while" in able.get("/assistants/1/publish").text
    assert "travel.txt" in write(able, "discord")
    assert requests_of(outside, "plan") == searches(outside) == []


def test_bot_says_that_the_web_failed(able: TestClient, outside: Outside, model: Model) -> None:
    choose(able, "discord", web="1")
    outside.reply = lambda request: (
        httpx.Response(432) if request.url.host == "api.tavily.com" else model(request)
    )
    assert write(able, "discord") == "The web could not be searched. Try again later."


def test_thorough_answer_counts_more(able: TestClient, outside: Outside) -> None:
    able.post("/assistants/1/publish", data=LOOK | {"hourly_limit": "7"})
    address = f"/chat/{public_id(able)}"
    assert "html" in ask(able, address=address)[-1]  # Five searches at most, so it counts as 5.
    assert "Too many" in ask(able, address=address)[-1]["error"]
    # Chat apps count towards the same limit.
    choose(able, "telegram", thorough="1")
    assert "Too many" in write(able, "telegram")
    assert "html" in ask(able, address=address, thorough="")[-1]
    assert "html" in ask(able, address=address, thorough="")[-1]
    assert "Too many" in ask(able, address=address, thorough="")[-1]["error"]


def test_low_limit_still_allows_one_thorough_answer() -> None:
    limit = RequestLimit()
    assert limit.take(1, 3, 5)
    assert not limit.take(1, 3)
    assert limit.take(2, 3)


@pytest.fixture
def program(able: TestClient) -> Program:
    return Program(able, new_key(able, "/assistants/1"))


@pytest.mark.parametrize("stream", [True, False])
def test_program_chooses_for_each_question(
    program: Program, outside: Outside, model: Model, stream: bool
) -> None:
    model.answer = lambda sent: "Jonas Beck [1] [2] [3]."

    def sources(**choices: Any) -> list[dict[str, Any]]:
        response = program.ask(ASKED, stream=stream, **choices)
        assert response.status_code == 200, response.text
        answer = events(response.text)[-2] if stream else response.json()
        found: list[dict[str, Any]] = answer["sources"]
        return found

    assert [source["document"] for source in sources()] == ["travel.txt"]
    assert searches(outside) == []
    found = sources(thorough=True, web=True)
    assert [source["document"] for source in found[:2]] == ["travel.txt", "staff.txt"]
    assert [source["url"] for source in found] == ["", "", LAW["url"]]


@pytest.mark.parametrize("stream", [True, False])
def test_numbers_do_not_skip_and_still_point_to_their_source(
    program: Program, able: TestClient, model: Model, stream: bool
) -> None:
    model.answer = lambda sent: "The law [3]. Jonas Beck [2][3], and nothing [8]."
    response = program.ask(ASKED, stream=stream, thorough=True, web=True)
    if stream:
        *pieces, answer, _ = events(response.text)
        text = "".join(piece["choices"][0]["delta"]["content"] for piece in pieces)
    else:
        answer = response.json()
        text = answer["choices"][0]["message"]["content"]
    assert text == "The law [1]. Jonas Beck [2] [1], and nothing."
    assert [source["number"] for source in answer["sources"]] == [1, 2]
    law, staff = answer["sources"]
    assert law["url"] == LAW["url"]
    assert staff["document"] == "staff.txt"
    # The saved conversation says the same.
    questions = able.get("/assistants/1/questions").text
    [address] = set(re.findall(r"/assistants/1\?conversation=[\w-]+", questions))
    page = able.get(address).text
    assert page.index(str(LAW["url"])) < page.index("staff.txt")


def test_bot_numbers_its_sources_in_order(able: TestClient, model: Model) -> None:
    model.answer = lambda sent: "The law [3]. Jonas Beck [2]."
    choose(able, "discord", thorough="1", web="1")
    text, sources = write(able, "discord").split("\n\nSources: ")
    assert text == "The law [1]. Jonas Beck [2]."
    assert sources.startswith("[1] ")
    assert str(LAW["url"]) in sources.split(", [2] ")[0]
    assert sources.endswith("[2] staff.txt")


def test_only_the_last_message_of_a_program_is_sent_to_the_web(
    program: Program, outside: Outside
) -> None:
    earlier = [{"role": "user", "content": "SECRET?"}, {"role": "assistant", "content": "SECRET"}]
    assert program.ask(earlier + ASKED, web=True).status_code == 200
    assert [sent["query"] for sent in searches(outside)] == [QUESTION]


@pytest.mark.parametrize("choice", ["thorough", "web"])
def test_program_cannot_choose_what_the_builder_did_not_allow(
    able: TestClient, program: Program, outside: Outside, choice: str
) -> None:
    allow(able, allow_thorough="", allow_web="")
    before = len(outside.requests)
    response = program.ask(ASKED, **{choice: True})
    assert response.status_code == 400
    assert "Its settings can change that" in response.json()["error"]["message"]
    assert len(outside.requests) == before


def test_program_learns_that_the_web_failed(
    program: Program, outside: Outside, model: Model
) -> None:
    outside.reply = lambda request: (
        httpx.Response(432) if request.url.host == "api.tavily.com" else model(request)
    )
    for stream in (True, False):
        response = program.ask(ASKED, web=True, stream=stream)
        assert response.status_code == 503
        assert "web could not be searched" in response.json()["error"]["message"]
        assert "credits" not in response.text


def test_run_searches_the_web_if_chosen(able: TestClient, outside: Outside, model: Model) -> None:
    add(able, question=QUESTION)
    model.answer = lambda sent: "CORRECT\nFine."
    assert "with the web" not in run_tests(able)
    assert searches(outside) == []
    page = run_tests(able, web="1")
    assert "with the web" in page
    assert "Correct" in page
    assert [sent["query"] for sent in searches(outside)] == [QUESTION]
    assert "Web" in words(able.get(TESTS).text)


def test_run_says_that_the_web_failed(able: TestClient, outside: Outside, model: Model) -> None:
    add(able, **TEST)
    outside.reply = lambda request: (
        httpx.Response(432) if request.url.host == "api.tavily.com" else model(request)
    )
    page = run_tests(able, web="1")
    assert "Could not be checked" in page
    assert "credits of the Tavily account are used up" in page


def test_run_needs_the_permission_for_the_web(able: TestClient) -> None:
    allow(able, allow_web="")
    add(able)
    assert "Search the web too" not in able.get(TESTS).text
    assert able.post(f"{TESTS}/runs", data={"web": "1"}).status_code == 400
