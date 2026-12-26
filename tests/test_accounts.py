import re
import time

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from ragitup.accounts import service
from ragitup.config import Config
from ragitup.web import MAX_BODY_BYTES
from tests.conftest import ADMIN

PUBLIC = {
    "/static",
    "/setup",
    "/login",
    "/chat/{public_id}",
    "/embed/{public_id}",
    "/embed/{public_id}.js",
}


def test_first_visit_leads_to_setup_and_then_the_dashboard(visitor: TestClient) -> None:
    assert visitor.get("/").headers["location"] == "/setup"
    assert visitor.get("/login").headers["location"] == "/setup"
    assert visitor.get("/setup").status_code == 200
    assert visitor.post("/setup", data=ADMIN).headers["location"] == "/"
    assert "ada" in visitor.get("/").text


def test_setup_works_only_once(admin: TestClient) -> None:
    second = {"username": "eve", "password": "another long password"}
    assert admin.get("/setup").headers["location"] == "/login"
    assert admin.post("/setup", data=second).headers["location"] == "/login"
    assert admin.post("/login", data=second).status_code == 400


@pytest.mark.parametrize("form", [{}, {**ADMIN, "username": " "}, {**ADMIN, "password": "short"}])
def test_setup_explains_bad_input(visitor: TestClient, form: dict[str, str]) -> None:
    response = visitor.post("/setup", data=form)
    assert response.status_code == 400
    assert 'role="alert"' in response.text


def test_every_private_page_redirects_a_signed_out_visitor(admin: TestClient) -> None:
    admin.cookies.clear()
    assert isinstance(admin.app, FastAPI)
    private = [r for r in iter_route_contexts(admin.app.routes) if r.path not in PUBLIC]
    assert {"/", "/logout"} <= {route.path for route in private}
    for route in private:
        for method in route.methods or ():
            assert route.path is not None
            response = admin.request(method, re.sub(r"{\w+}", "1", route.path))
            assert (response.status_code, response.headers["location"]) == (303, "/login")


def test_sign_out_ends_the_session_on_the_server(admin: TestClient) -> None:
    cookies = dict(admin.cookies)
    assert admin.post("/logout").headers["location"] == "/login"
    admin.cookies.update(cookies)
    assert admin.get("/").headers["location"] == "/login"


def test_sign_in(admin: TestClient) -> None:
    admin.cookies.clear()
    assert admin.post("/login", data={**ADMIN, "password": "wrong"}).status_code == 400
    assert admin.post("/login", data={**ADMIN, "username": "nobody"}).status_code == 400
    assert admin.post("/login", data={**ADMIN, "username": "ADA"}).headers["location"] == "/"
    assert admin.get("/").status_code == 200


def test_session_expires(admin: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + service.SESSION_SECONDS + 1)
    assert admin.get("/").headers["location"] == "/login"


def test_password_and_session_token_are_not_stored_as_plain_text(
    admin: TestClient, config: Config
) -> None:
    stored = b"".join(file.read_bytes() for file in config.data_dir.iterdir() if file.is_file())
    assert b"ada" in stored
    assert ADMIN["password"].encode() not in stored
    assert admin.cookies["ragitup_session"].encode() not in stored


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
    ],
)
def test_changes_requested_by_another_website_are_refused(
    admin: TestClient, headers: dict[str, str]
) -> None:
    assert admin.post("/logout", headers=headers).status_code == 403
    assert admin.get("/").status_code == 200


@pytest.mark.parametrize(
    "headers", [{"Sec-Fetch-Site": "same-origin"}, {"Origin": "http://testserver"}]
)
def test_changes_from_our_own_pages_are_accepted(
    admin: TestClient, headers: dict[str, str]
) -> None:
    assert admin.post("/logout", headers=headers).status_code == 303


def test_unknown_host_names_are_refused(visitor: TestClient) -> None:
    headers = {"Host": "evil.example", "Origin": "http://evil.example"}
    assert visitor.post("/setup", data=ADMIN, headers=headers).status_code == 400
    assert visitor.get("/setup").status_code == 200


def test_large_requests_are_refused_before_they_are_read(visitor: TestClient) -> None:
    assert visitor.post("/login", content=b"x" * (MAX_BODY_BYTES + 1)).status_code == 413
    # A generator is sent without saying how large it is.
    assert visitor.post("/login", content=iter([b"x"])).status_code == 411


def test_browser_checks_for_new_styles(visitor: TestClient) -> None:
    assert visitor.get("/static/app.css").headers["cache-control"] == "no-cache"


def test_repeated_failures_pause_sign_in(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrong = {**ADMIN, "password": "wrong"}
    for _ in range(service.MAX_FAILURES):
        assert "not correct" in admin.post("/login", data=wrong).text
    assert "Too many failed attempts" in admin.post("/login", data=ADMIN).text
    assert admin.get("/").status_code == 200

    later = time.monotonic() + service.PAUSE_SECONDS + 1
    monkeypatch.setattr(time, "monotonic", lambda: later)
    # One more mistake must not start the next pause.
    assert "not correct" in admin.post("/login", data=wrong).text
    assert admin.post("/login", data=ADMIN).status_code == 303
