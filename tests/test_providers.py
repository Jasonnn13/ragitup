import logging
import re
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.main import create_app
from ragitup.retrieval.index import Index
from tests.conftest import ADMIN, CONNECTION, DEFAULTS, KEY, Outside, openrouter, stored_data


def test_models_can_be_chosen_only_after_connecting(admin: TestClient) -> None:
    assert "Save the connection first" in admin.get("/models").text
    assert admin.post("/models/defaults", data=DEFAULTS).status_code == 400
    admin.post("/models/connection", data=CONNECTION)
    assert "Acme/Embed" in admin.get("/models").text


def test_rejected_key_is_explained_and_not_saved(admin: TestClient) -> None:
    response = admin.post("/models/connection", data={**CONNECTION, "api_key": "sk-wrong"})
    assert response.status_code == 400
    assert "did not accept this API key" in response.text
    assert "sk-wrong" not in response.text
    assert "Save the connection first" in admin.get("/models").text


@pytest.mark.parametrize("key", ["", "two words", "clé"])
def test_malformed_key_is_explained(admin: TestClient, key: str) -> None:
    response = admin.post("/models/connection", data={**CONNECTION, "api_key": key})
    assert response.status_code == 400
    assert "Enter the API key exactly" in response.text


def test_rejected_replacement_keeps_the_working_key(connected: TestClient) -> None:
    connected.post("/models/connection", data={**CONNECTION, "api_key": "sk-wrong"})
    assert connected.post("/models/connection/test").status_code == 303


def test_name_can_change_without_entering_the_key_again(connected: TestClient) -> None:
    form = {"name": "Work account", "api_key": ""}
    assert connected.post("/models/connection", data=form).status_code == 303
    assert "Work account" in connected.get("/models").text
    assert connected.post("/models/connection/test").status_code == 303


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
    response = connected.post("/models/connection/test")
    assert response.status_code == 400
    assert message in response.text
    page = connected.get("/models")
    assert page.status_code == 200
    assert message in page.text


def test_saved_key_never_appears_as_plain_text(
    admin: TestClient, config: Config, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    admin.post("/models/connection", data=CONNECTION)
    pages = admin.get("/models").text + admin.get("/").text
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
        ({"embedding": "acme/chat"}, "is not in OpenRouter&#39;s list for “Search model”"),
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
    free, paid = page.split('<optgroup label="Free">')[1].split('<optgroup label="Paid">')[:2]
    assert re.findall(r'value="(./[^"]+)"', free) == ["z/free"]
    offered = re.findall(r'value="(./[^"]+)"', paid.split("</optgroup>")[0])
    assert offered == ["a/per-request", "b/unknown", "c/router"]


def test_chosen_model_that_is_no_longer_offered_stays_visible(
    connected: TestClient, outside: Outside
) -> None:
    connected.post("/models/defaults", data=DEFAULTS)
    outside.reply = lambda request: httpx.Response(200, json={"data": []})
    assert 'value="acme/chat" selected' in connected.get("/models").text


def test_models_can_be_tried_before_saving(connected: TestClient, outside: Outside) -> None:
    page = connected.post("/models/defaults/test", data=DEFAULTS).text
    assert page.count("This model works.") == 3
    assert 'value="acme/chat" selected' not in connected.get("/models").text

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
    assert (page.count("Done"), page.count("To do")) == (1, 3)
    connected.post("/models/defaults", data=DEFAULTS)
    assert connected.get("/").text.count("Done") == 2
