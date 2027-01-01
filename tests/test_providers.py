import json
import logging
import re
import socket
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.main import create_app
from ragitup.providers.catalog import PROVIDERS
from ragitup.retrieval.index import Index
from tests.conftest import (
    ADMIN,
    CONNECTION,
    DEFAULTS,
    FORM,
    KEY,
    LEAVE,
    Outside,
    ask,
    chat_events,
    openrouter,
    passages,
    stored_data,
    upload,
)
from tests.test_assistants import chat_requests


def test_models_can_be_chosen_only_after_connecting(admin: TestClient) -> None:
    assert "Connect a provider first" in admin.get("/models").text
    assert admin.post("/models/defaults", data=DEFAULTS).status_code == 400
    admin.post("/models/new/openrouter", data=CONNECTION)
    assert "Acme/Embed" in admin.get("/models").text


def test_rejected_key_is_explained_and_not_saved(admin: TestClient) -> None:
    response = admin.post("/models/new/openrouter", data={**CONNECTION, "api_key": "sk-wrong"})
    assert response.status_code == 400
    assert "did not accept this API key" in response.text
    assert "sk-wrong" not in response.text
    assert "Connect a provider first" in admin.get("/models").text


@pytest.mark.parametrize("key", ["", "two words", "clé"])
def test_missing_or_malformed_key_is_explained(admin: TestClient, key: str) -> None:
    response = admin.post("/models/new/openrouter", data={**CONNECTION, "api_key": key})
    assert response.status_code == 400
    assert "Enter the API key" in response.text


def test_rejected_replacement_keeps_the_working_key(connected: TestClient) -> None:
    form = {**CONNECTION, "api_key": "sk-wrong"}
    assert connected.post("/models/connections/1", data=form).status_code == 400
    assert connected.post("/models/connections/1/test").status_code == 303


def test_name_can_change_without_entering_the_key_again(connected: TestClient) -> None:
    form = {**CONNECTION, "name": "Work account", "api_key": ""}
    assert connected.post("/models/connections/1", data=form).status_code == 303
    assert "Work account" in connected.get("/models").text
    assert connected.post("/models/connections/1/test").status_code == 303


def unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("timeout", request=request)


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (unreachable, "could not be reached"),
        (lambda request: httpx.Response(401), "did not accept this API key"),
        (lambda request: httpx.Response(503), "HTTP 503"),
        (lambda request: httpx.Response(200, text="<html>"), "could not be read"),
    ],
)
def test_problems_with_openrouter_are_explained(
    connected: TestClient,
    outside: Outside,
    reply: Callable[[httpx.Request], httpx.Response],
    message: str,
) -> None:
    outside.reply = reply
    response = connected.post("/models/connections/1/test")
    assert response.status_code == 400
    assert message in response.text
    page = connected.get("/models")
    assert page.status_code == 200
    assert message in page.text


def test_saved_key_never_appears_as_plain_text(
    admin: TestClient, config: Config, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    admin.post("/models/new/openrouter", data=CONNECTION)
    pages = "".join(admin.get(url).text for url in ("/models", "/models/connections/1", "/"))
    stored = stored_data(config)
    assert b"OpenRouter" in stored
    assert KEY.encode() not in stored
    assert KEY not in pages
    assert KEY not in caplog.text


def test_default_models_survive_a_restart(
    connected: TestClient, outside: Outside, config: Config, index: Index
) -> None:
    assert connected.post("/models/defaults", data=DEFAULTS).status_code == 303
    with TestClient(create_app(config, httpx.MockTransport(outside), index)) as restarted:
        restarted.post("/login", data=ADMIN)
        page = restarted.get("/models").text
    for model in DEFAULTS.values():
        assert f'value="{model}" selected' in page


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"llm": ""}, "Choose a model for “Answer model”"),
        ({"embedding": "1:acme/chat"}, "is not in the list of “OpenRouter” for “Embedding model”"),
    ],
)
def test_bad_model_choice_is_explained(
    connected: TestClient, change: dict[str, str], message: str
) -> None:
    response = connected.post("/models/defaults", data={**DEFAULTS, **change})
    assert response.status_code == 400
    assert message in response.text


def test_free_models_are_listed_first(connected: TestClient, outside: Outside) -> None:
    prices = {
        "a/per-request": {"prompt": "0", "completion": "0", "request": "0.001"},
        "b/unknown": None,
        "c/router": {"prompt": "-1", "completion": "-1"},
        "z/free": {"prompt": "0", "completion": "0"},
    }
    models = [{"id": name, "name": name, "pricing": price} for name, price in prices.items()]
    outside.reply = lambda request: httpx.Response(200, json={"data": models})
    page = connected.get("/models").text
    free, paid = page.split('<optgroup label="OpenRouter: free">')[1].split(
        '<optgroup label="OpenRouter: paid">'
    )[:2]
    assert re.findall(r'value="1:(./[^"]+)"', free) == ["z/free"]
    offered = re.findall(r'value="1:(./[^"]+)"', paid.split("</optgroup>")[0])
    assert offered == ["a/per-request", "b/unknown", "c/router"]


def test_chosen_model_that_is_no_longer_offered_stays_visible(
    connected: TestClient, outside: Outside
) -> None:
    connected.post("/models/defaults", data=DEFAULTS)
    outside.reply = lambda request: httpx.Response(200, json={"data": []})
    assert 'value="1:acme/chat" selected' in connected.get("/models").text


def test_models_can_be_tried_before_saving(connected: TestClient, outside: Outside) -> None:
    page = connected.post("/models/defaults/test", data=DEFAULTS).text
    assert page.count("This model works.") == 3
    assert 'value="1:acme/chat" selected' not in connected.get("/models").text

    def reply(request: httpx.Request) -> httpx.Response:
        busy = {"/embeddings": 404, "/rerank": 429}
        for path, status in busy.items():
            if request.url.path.endswith(path):
                return httpx.Response(status)
        return openrouter(request)

    outside.reply = reply
    page = connected.post("/models/defaults/test", data=DEFAULTS).text
    assert page.count("This model works.") == 1
    assert "cannot offer this model to your account" in page
    assert "Free models also have a limit per day" in page
    assert connected.post("/models/defaults/test", data={}).status_code == 400


def test_picture_model_must_see_the_test_picture(connected: TestClient, outside: Outside) -> None:
    chosen = DEFAULTS | {"picture": "1:acme/chat"}
    page = connected.post("/models/defaults/test", data=chosen).text
    assert page.count("This model works.") == 3
    assert "did not see the test picture" in page
    outside.reply = lambda request: (
        httpx.Response(200, text=chat_events("Red."))
        if request.url.path.endswith("/chat/completions")
        else openrouter(request)
    )
    page = connected.post("/models/defaults/test", data=chosen).text
    assert page.count("This model works.") == 4
    [picture, _] = chat_requests(outside)[-1]["messages"][1]["content"]
    assert picture["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_only_models_that_see_are_offered_for_pictures(
    connected: TestClient, outside: Outside
) -> None:
    kinds = {"a/reads": ["text"], "b/sees": ["text", "image"]}
    models = [
        {"id": name, "name": name, "architecture": {"input_modalities": inputs}}
        for name, inputs in kinds.items()
    ]
    outside.reply = lambda request: httpx.Response(200, json={"data": models})
    choices = {"llm": "1:a/reads", "embedding": "1:a/reads", "picture": "1:a/reads"}
    refused = connected.post("/models/defaults", data=choices)
    assert "for “Picture model”" in refused.text
    choices["picture"] = "1:b/sees"
    assert connected.post("/models/defaults", data=choices).status_code == 303
    assert 'value="1:b/sees" selected' in connected.get("/models").text


def test_ranking_model_is_optional(connected: TestClient) -> None:
    assert connected.post("/models/defaults", data={**DEFAULTS, "rerank": ""}).status_code == 303


def test_changed_secret_key_asks_for_the_api_key_again(
    connected: TestClient, outside: Outside, config: Config, index: Index
) -> None:
    (config.data_dir / "secret.key").write_text("a different secret")
    with TestClient(create_app(config, httpx.MockTransport(outside), index)) as restarted:
        restarted.post("/login", data=ADMIN)
        assert "Enter the API key again" in restarted.get("/models").text


def test_overview_shows_what_is_left_to_set_up(connected: TestClient) -> None:
    page = connected.get("/").text
    # The next step has a button instead.
    assert (page.count("Done"), page.count("To do")) == (1, 2)
    assert 'aria-label="Start: Choose the default models"' in page
    connected.post("/models/defaults", data=DEFAULTS)
    assert connected.get("/").text.count("Done") == 2


LOCAL = {"name": "Workstation", "api_key": "", "base_url": "http://models.test:8032/v1"}


def workstation(request: httpx.Request) -> httpx.Response:
    """OpenRouter, and beside it a model server that needs no key and has no ranking model."""
    if request.url.host != "models.test":
        return openrouter(request)
    assert "authorization" not in request.headers
    if request.url.path == "/v1/models":
        names = ("llama4:8b", "bge-m3", "whisper-1")
        return httpx.Response(200, json={"data": [{"id": name} for name in names]})
    request.headers["authorization"] = f"Bearer {KEY}"
    return openrouter(request)


@pytest.fixture
def two(connected: TestClient, outside: Outside) -> TestClient:
    """An admin connected to OpenRouter (ID 1) and a model server (ID 2)."""
    outside.reply = workstation
    assert connected.post("/models/new/compatible", data=LOCAL).status_code == 303
    return connected


def test_models_of_two_providers_work_together(two: TestClient, outside: Outside) -> None:
    page = two.get("/models").text
    # This server does not say which models see pictures, so its answer model is offered for them.
    assert re.findall(r'value="2:([^"]+)"', page) == ["llama4:8b", "bge-m3", "llama4:8b"]
    chosen = {"llm": "2:llama4:8b", "embedding": "2:bge-m3", "rerank": "1:acme/rank"}
    assert two.post("/models/defaults", data=chosen).status_code == 303
    assert two.post("/knowledge", data={"name": "Handbook"}).status_code == 303
    assert "Ready" in upload(two, "leave.txt", LEAVE)
    outside.requests.clear()
    assert passages(ask(two, "vacation days", rerank="on")) == [LEAVE.decode()]
    used = [(r.url.host, json.loads(r.content)["model"]) for r in outside.requests]
    assert used == [("models.test", "bge-m3"), ("openrouter.ai", "acme/rank")]
    assert "bge-m3 (Workstation)" in two.get("/knowledge/1/settings").text


def test_one_provider_can_be_down_while_the_others_work(two: TestClient, outside: Outside) -> None:
    two.post("/models/defaults", data={**DEFAULTS, "llm": "2:llama4:8b"})
    outside.reply = lambda r: unreachable(r) if r.url.host == "models.test" else openrouter(r)
    page = two.get("/models").text
    assert "Workstation could not be reached" in page
    assert 'value="2:llama4:8b" selected>llama4:8b (Workstation)' in page
    assert 'value="1:acme/chat"' in page
    without_ranking = {**DEFAULTS, "llm": "2:llama4:8b", "rerank": ""}
    assert two.post("/models/defaults", data=without_ranking).status_code == 303
    response = two.post("/models/defaults", data={**DEFAULTS, "llm": "2:other"})
    assert "Workstation could not be reached" in response.text


def test_saved_key_is_never_sent_to_a_new_address(connected: TestClient, outside: Outside) -> None:
    outside.requests.clear()
    form = {**CONNECTION, "api_key": "", "base_url": "https://elsewhere.test/v1"}
    response = connected.post("/models/connections/1", data=form)
    assert response.status_code == 400
    assert "Enter the API key again" in response.text
    assert {request.url.host for request in outside.requests} == {"openrouter.ai"}


@pytest.mark.parametrize(
    "url",
    ["", "models.test/v1", "ftp://models.test", "http://", "http://me:pw@models.test/v1"]
    + ["http://models.test/v1?key=1", "http://models.test/#x", "http://models.test/a b"],
)
def test_bad_address_is_explained(admin: TestClient, outside: Outside, url: str) -> None:
    response = admin.post("/models/new/compatible", data={**LOCAL, "base_url": url})
    assert response.status_code == 400
    assert "Enter an address such as" in response.text
    assert outside.requests == []


def test_names_are_unique(connected: TestClient) -> None:
    assert 'value="OpenRouter 2"' in connected.get("/models/new/openrouter").text
    response = connected.post("/models/new/openrouter", data={**CONNECTION, "name": "openROUTER"})
    assert "already a connection with this name" in response.text


def test_connection_in_use_cannot_be_deleted(assistant: TestClient) -> None:
    assistant.post("/assistants/1/settings", data=FORM | {"llm": "1:acme/chat"})
    response = assistant.post("/models/connections/1/delete")
    assert response.status_code == 400
    for use in ("the default models", "base “Handbook”", "the assistant “HR helper”"):
        assert use in response.text


def test_unused_connection_can_be_deleted(two: TestClient) -> None:
    assert two.post("/models/connections/2/delete").status_code == 303
    assert two.get("/models/connections/2").status_code == 404
    # A new connection must not take over the models of the deleted one.
    two.post("/models/new/compatible", data=LOCAL)
    assert two.get("/models/connections/3").status_code == 200


def test_unlisted_model_can_be_added_by_hand(connected: TestClient) -> None:
    form = {"type": "llm", "model": "acme/secret"}
    chosen = {**DEFAULTS, "llm": "1:acme/secret"}
    assert connected.post("/models/defaults", data=chosen).status_code == 400
    assert connected.post("/models/connections/1/models", data=form).status_code == 303
    assert connected.post("/models/defaults", data=chosen).status_code == 303
    connected.post("/models/connections/1/models", data=form | {"action": "remove"})
    assert 'value="acme/secret"' not in connected.get("/models/connections/1").text
    for bad in ({"type": "llm", "model": "two words"}, {"type": "x", "model": "acme/x"}):
        assert connected.post("/models/connections/1/models", data=bad).status_code == 400


def test_unknown_provider_is_not_found(admin: TestClient) -> None:
    assert admin.get("/models/new/acme").status_code == 404
    assert admin.post("/models/new/acme", data=CONNECTION).status_code == 404


def test_all_providers_can_be_chosen_from_one_page(admin: TestClient) -> None:
    page = admin.get("/models/new").text
    for kind in PROVIDERS:
        assert page.count(f'href="/models/new/{kind}" data-popup') == 1 + (kind == "compatible")
    assert "Show all" in admin.get("/models").text


@pytest.mark.parametrize("kind", PROVIDERS)
def test_every_provider_has_a_form(admin: TestClient, kind: str) -> None:
    page = admin.get(f"/models/new/{kind}").text
    assert f'value="{PROVIDERS[kind].base_url}"' in page


@pytest.mark.parametrize(
    ("ip", "allowed"),
    [
        ("169.254.169.254", False),
        ("::ffff:169.254.169.254", False),
        ("64:ff9b::a9fe:a9fe", False),
        ("2002:a9fe:a9fe::1", False),
        ("64:ff9b::5db8:d70e", True),
        ("fd00:ec2::254", False),
        ("0.0.0.0", False),  # noqa: S104
        ("127.0.0.1", True),
        ("192.168.1.20", True),
    ],
)
def test_cloud_metadata_is_not_a_model_server(
    admin: TestClient, outside: Outside, monkeypatch: pytest.MonkeyPatch, ip: str, allowed: bool
) -> None:
    outside.reply = workstation
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (ip, 0))])
    response = admin.post("/models/new/compatible", data=LOCAL)
    assert response.status_code == (303 if allowed else 400)
    assert ("This address cannot be used" in response.text) is not allowed
    assert bool(outside.requests) is allowed


def test_checked_name_is_the_one_that_is_connected_to(
    admin: TestClient, outside: Outside, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked_up = []

    def look_up(host: str, *args: object, **options: object) -> list[object]:
        looked_up.append(host)
        return [(0, 0, 0, "", ("169.254.169.254", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", look_up)
    # Python itself would look up "strasse.test" for this name, which is another server.
    form = {**LOCAL, "base_url": "http://xn--strae-oqa.test/v1"}
    assert admin.post("/models/new/compatible", data=form).status_code == 400
    assert looked_up == ["xn--strae-oqa.test"]
