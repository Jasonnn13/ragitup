import logging
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from ragitup.config import Config
from ragitup.main import create_app
from tests.conftest import ADMIN, Outside

KEY = "sk-or-v1-valid"
CONNECTION = {"name": "OpenRouter", "api_key": KEY}
DEFAULTS = {"llm": "acme/chat", "embedding": "acme/embed", "rerank": "acme/rank"}
MODELS = {"text": "acme/chat", "embeddings": "acme/embed", "rerank": "acme/rank"}


def openrouter(request: httpx.Request) -> httpx.Response:
    if request.url.host != "openrouter.ai":
        return httpx.Response(200)
    if request.headers["authorization"] != f"Bearer {KEY}":
        return httpx.Response(401, json={"error": {"message": "User not found."}})
    if request.url.path.endswith("/key"):
        return httpx.Response(200, json={"data": {}})
    model = MODELS[request.url.params["output_modalities"]]
    return httpx.Response(200, json={"data": [{"id": model, "name": model.title()}]})


@pytest.fixture
def connected(admin: TestClient, outside: Outside) -> TestClient:
    outside.reply = openrouter
    assert admin.post("/models/connection", data=CONNECTION).status_code == 303
    return admin


def test_models_can_be_chosen_only_after_connecting(admin: TestClient, outside: Outside) -> None:
    outside.reply = openrouter
    assert "Save the connection first" in admin.get("/models").text
    assert admin.post("/models/defaults", data=DEFAULTS).status_code == 400
    admin.post("/models/connection", data=CONNECTION)
    assert "Acme/Embed" in admin.get("/models").text


def test_rejected_key_is_explained_and_not_saved(admin: TestClient, outside: Outside) -> None:
    outside.reply = openrouter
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
    admin: TestClient, outside: Outside, config: Config, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    outside.reply = openrouter
    admin.post("/models/connection", data=CONNECTION)
    pages = admin.get("/models").text + admin.get("/").text
    stored = b"".join(file.read_bytes() for file in config.data_dir.iterdir())
    assert b"OpenRouter" in stored
    assert KEY.encode() not in stored
    assert KEY not in pages
    assert KEY not in caplog.text


def test_default_models_survive_a_restart(
    connected: TestClient, outside: Outside, config: Config
) -> None:
    assert connected.post("/models/defaults", data=DEFAULTS).status_code == 303
    with TestClient(create_app(config, httpx.MockTransport(outside))) as restarted:
        restarted.post("/login", data=ADMIN)
        page = restarted.get("/models").text
    for model in DEFAULTS.values():
        assert f'value="{model}" autocomplete' in page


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


def test_ranking_model_is_optional(connected: TestClient) -> None:
    assert connected.post("/models/defaults", data={**DEFAULTS, "rerank": ""}).status_code == 303


def test_changed_secret_key_asks_for_the_api_key_again(
    connected: TestClient, outside: Outside, config: Config
) -> None:
    (config.data_dir / "secret.key").write_text("a different secret")
    with TestClient(create_app(config, httpx.MockTransport(outside))) as restarted:
        restarted.post("/login", data=ADMIN)
        assert "Enter the API key again" in restarted.get("/models").text


def test_overview_shows_what_is_left_to_set_up(connected: TestClient) -> None:
    page = connected.get("/").text
    assert (page.count("Done"), page.count("To do")) == (1, 1)
    connected.post("/models/defaults", data=DEFAULTS)
    assert connected.get("/").text.count("Done") == 2
