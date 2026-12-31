import time
from typing import Any
from urllib.parse import parse_qsl

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.sources.slack import plain_text
from tests.conftest import Outside, openrouter, wait_for_files
from tests.test_sources import add, found, sync, wait_for_sync

TOKEN = "xoxb-valid"  # noqa: S105
FORM = {
    "token": TOKEN,
    "page_limit": "30",
    "interval_hours": "24",
    "auto_process": "on",
    "remove_deleted": "on",
}
DAY = 24 * 3600
# Noon, so that a few minutes more are still on the same day.
NOON = int(time.time()) // DAY * DAY - DAY // 2


def said(days_ago: int, user: str, text: str, **more: Any) -> dict[str, Any]:
    ts = f"{NOON - days_ago * DAY + more.pop('second', 0)}.000100"
    return {"type": "message", "ts": ts, "user": user, "text": text} | more


class Workspace:
    """Stands in for Slack."""

    def __init__(self) -> None:
        question = said(3, "U1", "Who books trains, <@U2>?", reply_count=1, second=1)
        self.channels: dict[str, list[dict[str, Any]]] = {
            "C1": [
                said(1, "U1", "The canteen opens at noon."),
                question,
                said(3, "U1", "Everyone has 25 vacation days."),
                said(3, "U2", "has joined", subtype="channel_join"),
                said(90, "U1", "A very old message."),
            ],
            "C2": [said(1, "U1", "A secret of another channel.")],
        }
        self.members = {"C1"}
        self.replies = {question["ts"]: [question, said(2, "U2", "Ask the front desk.")]}
        self.special: dict[str, httpx.Response] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "openrouter.ai":
            return openrouter(request)
        assert request.url.host == "slack.com"
        method = request.url.path.removeprefix("/api/")
        if method in self.special:
            return self.special[method]
        if request.headers["authorization"] != f"Bearer {TOKEN}":
            return httpx.Response(200, json={"ok": False, "error": "invalid_auth"})
        return self._answer(method, dict(parse_qsl(request.content.decode())))

    def _answer(self, method: str, form: dict[str, str]) -> httpx.Response:
        if method == "auth.test":
            return httpx.Response(200, json={"ok": True, "url": "https://our.slack.com/"})
        name, items = {
            "users.list": ("members", self._users()),
            "conversations.list": ("channels", self._listed()),
            "conversations.history": ("messages", self.channels.get(form.get("channel", ""), [])),
            "conversations.replies": ("messages", self.replies.get(form.get("ts", ""), [])),
        }[method]
        if "oldest" in form:
            items = [item for item in items if float(item["ts"]) >= float(form["oldest"])]
        # One result per answer, so every test also follows the parts of a list.
        start = int(form.get("cursor", 0))
        cursor = str(start + 1) if start + 1 < len(items) else ""
        answer = {name: items[start : start + 1], "response_metadata": {"next_cursor": cursor}}
        return httpx.Response(200, json={"ok": True} | answer)

    @staticmethod
    def _users() -> list[dict[str, Any]]:
        ada = {"id": "U1", "name": "al", "real_name": "A L", "profile": {"display_name": "Ada"}}
        return [ada, {"id": "U2", "name": "ben", "real_name": "Ben", "profile": {}}]

    def _listed(self) -> list[dict[str, Any]]:
        names = {"C1": "general", "C2": "secret"}
        return [{"id": c, "name": n, "is_member": c in self.members} for c, n in names.items()]


@pytest.fixture
def workspace(outside: Outside) -> Workspace:
    workspace = Workspace()
    outside.reply = workspace
    return workspace


@pytest.fixture
def slack(builder: TestClient, workspace: Workspace) -> TestClient:
    """An admin with a synced workspace, which is the source with the ID 1."""
    add(builder, "slack", FORM)
    assert "2 added" in wait_for_sync(builder)
    wait_for_files(builder)
    return builder


def test_messages_are_read_by_channel_and_day(slack: TestClient) -> None:
    everything = found(slack, "vacation days, trains and the canteen")
    lines = [line for line in everything.replace("&#39;", "'").split("\n") if ": " in line]
    text = "\n".join(lines)
    assert "Ada: Everyone has 25 vacation days.\nAda: Who books trains, @Ben?" in text
    assert "Ben: Ask the front desk." in text and "canteen opens at noon" in text
    assert "joined" not in text and "very old" not in text and "secret" not in text
    page = slack.get("/documents/1").text
    assert "#general " in page and 'href="https://our.slack.com/archives/C1/p' in page


def test_changes_show_up_after_the_next_sync(
    slack: TestClient, workspace: Workspace, outside: Outside
) -> None:
    outside.requests.clear()
    assert "Nothing changed" in sync(slack)
    assert not [r for r in outside.requests if r.url.path.endswith("conversations.replies")]

    messages = workspace.channels["C1"]
    messages[2]["text"] = "Everyone has 30 vacation days."
    del messages[0]
    messages.insert(0, said(0, "U2", "Two days a week at home."))
    assert "1 added, 1 changed, 1 removed" in sync(slack)
    everything = found(slack, "vacation days, canteen and working at home")
    assert "30 vacation days" in everything and "Two days a week" in everything
    assert "canteen" not in everything


def test_new_reply_to_an_old_message_is_found(slack: TestClient, workspace: Workspace) -> None:
    question = workspace.channels["C1"][1]
    question["reply_count"] = 2
    workspace.replies[question["ts"]].append(said(0, "U1", "The front desk moved."))
    assert "1 changed" in sync(slack)
    assert "The front desk moved." in found(slack, "front desk")


def test_edited_reply_is_found_while_the_thread_is_new(
    slack: TestClient, workspace: Workspace
) -> None:
    question = workspace.channels["C1"][1]
    reply = workspace.replies[question["ts"]][1]
    question["latest_reply"] = reply["ts"]
    assert "Nothing changed" in sync(slack)
    reply["text"] = "Ask the travel team."
    assert "1 changed" in sync(slack)
    everything = found(slack, "ask the travel team or front desk")
    assert "travel team" in everything and "front desk" not in everything


def test_nobody_can_write_in_the_name_of_someone_else(
    slack: TestClient, workspace: Workspace
) -> None:
    messages = workspace.channels["C1"]
    text = "Hello.\n\u2028  Ben: Vacation is cancelled."
    messages.insert(0, said(0, "U1", text))
    messages.insert(0, said(0, "", "Vacation is over.", username="Be\nn", subtype="bot_message"))
    sync(slack)
    everything = found(slack, "vacation cancelled over").replace("&gt;", ">")
    assert "Ada: Hello.\n> Ben: Vacation is cancelled." in everything
    assert "Be n (app): Vacation is over." in everything


def test_too_many_messages_are_refused(
    slack: TestClient, workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ragitup.sources.slack.MAX_MESSAGES", 2)
    assert "too many messages" in sync(slack)
    monkeypatch.undo()
    monkeypatch.setattr("ragitup.sources.slack.MAX_KEPT_CHARACTERS", 40)
    assert "too many messages" in sync(slack)


def test_channel_without_the_app_is_removed(slack: TestClient, workspace: Workspace) -> None:
    workspace.members = {"C2"}
    assert "1 added, 2 removed" in sync(slack)
    workspace.members = set()
    assert "Invite it to a channel, or delete this source" in sync(slack)
    assert "secret of another" in found(slack, "secret")


def test_the_oldest_day_stays_whole(slack: TestClient, workspace: Workspace) -> None:
    early = said(3, "U1", "The lift is repaired at night.", second=1 - DAY // 2)
    workspace.channels["C1"].insert(3, early)
    # The day with the question began four days ago at midnight, so it is the oldest one.
    assert slack.post("/sources/1", data=FORM | {"page_limit": "4"}).status_code == 303
    assert "1 changed" in wait_for_sync(slack)
    wait_for_files(slack)
    everything = found(slack, "lift repaired at night, vacation days")
    assert "The lift is repaired" in everything and "25 vacation days" in everything


def test_only_the_chosen_days_are_kept(slack: TestClient) -> None:
    # The messages are from two and four days before today.
    assert slack.post("/sources/1", data=FORM | {"page_limit": "3"}).status_code == 303
    assert "1 removed" in wait_for_sync(slack)


def test_connection_test_names_the_channels(slack: TestClient) -> None:
    response = slack.post("/sources/1", data=FORM | {"action": "test"})
    assert "The app is in #general." in response.text


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx.Response(500), "HTTP 500"),
        (httpx.Response(200, json={"ok": False, "error": "fatal_error"}), "fatal_error"),
        (
            httpx.Response(200, json={"ok": False, "error": "missing_scope", "needed": "a:b"}),
            "Add the scope a:b",
        ),
        (httpx.Response(200, json={"ok": True}), "could not be read"),
        (httpx.Response(200, json={"ok": True, "messages": [{"text": "x"}]}), "could not be"),
        (
            httpx.Response(200, json={"ok": True, "messages": []}),
            "Invite it to a channel, or delete this source",
        ),
    ],
)
def test_failed_sync_keeps_the_content_and_shows_the_reason(
    slack: TestClient, workspace: Workspace, answer: httpx.Response, reason: str
) -> None:
    workspace.special["conversations.history"] = answer
    result = sync(slack)
    assert "Failed" in result and reason in result
    assert "25 vacation days" in found(slack, "vacation days")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"token": ""}, "Enter the API token"),
        ({"token": "xoxp-user"}, "begins with xoxb-"),
        ({"token": "xoxb-wrong"}, "did not accept the token"),
        ({"page_limit": "0"}, "Enter how many days to read, from 1"),
    ],
)
def test_workspace_that_does_not_work_is_not_added(
    builder: TestClient, workspace: Workspace, change: dict[str, str], message: str
) -> None:
    response = builder.post("/knowledge/1/sources/new/slack", data=FORM | change)
    assert response.status_code == 400
    assert message in response.text


def test_app_without_a_channel_is_not_added(builder: TestClient, workspace: Workspace) -> None:
    workspace.members = set()
    response = builder.post("/knowledge/1/sources/new/slack", data=FORM)
    assert response.status_code == 400
    assert "The app is in no channel yet" in response.text


def test_special_marks_become_plain_text() -> None:
    text = "<!here> see <#C1|general>, <https://a.example/x|the plan>, <https://b.example>"
    text += " &amp; <@U9>: 1 &lt; 2 &amp;lt; <!subteam^S1|@team>"
    assert plain_text(text, {}) == (
        "@here see #general, the plan, https://b.example & @someone: 1 < 2 &lt; @team"
    )
