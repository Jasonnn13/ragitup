import html
import re
import time
from collections.abc import Iterator
from typing import Any
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from ragitup.accounts import service
from ragitup.config import Config
from ragitup.db import Row
from ragitup.web import MAX_BODY_BYTES
from tests.conftest import ADMIN, join, link_token, stored_data

PUBLIC = {
    "/static",
    "/setup",
    "/login",
    "/join",
    "/chat/{public_id}",
    "/chat/{public_id}/rating",
    "/embed/{public_id}",
    "/embed/{public_id}.js",
}


@pytest.mark.empty_database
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


def private_requests(client: TestClient) -> Iterator[tuple[str, str]]:
    """Return the method and address of everything that needs an account."""
    assert isinstance(client.app, FastAPI)
    for route in iter_route_contexts(client.app.routes):
        if route.path not in PUBLIC:
            assert route.path is not None
            for method in route.methods or ():
                yield method, re.sub(r"{\w+}", "1", route.path)


def test_every_private_page_redirects_a_signed_out_visitor(admin: TestClient) -> None:
    admin.cookies.clear()
    requests = list(private_requests(admin))
    assert {("GET", "/"), ("POST", "/logout"), ("GET", "/accounts")} <= set(requests)
    for method, path in requests:
        response = admin.request(method, path)
        back = f"?next={quote(path, safe='')}" if method == "GET" and path != "/" else ""
        assert (response.status_code, response.headers["location"]) == (303, f"/login{back}")


def test_sign_in_leads_back_to_the_page(assistant: TestClient) -> None:
    assistant.cookies.clear()
    login = assistant.get("/assistants/1?conversation=a%26b").headers["location"]
    page = assistant.get(login).text
    [back] = re.findall(r'name="next" value="([^"]*)"', page)
    assert html.unescape(back) == "/assistants/1?conversation=a%26b"
    form = ADMIN | {"next": html.unescape(back)}
    page = assistant.post("/login", data=form | {"password": "wrong"}).text
    assert f'name="next" value="{back}"' in page
    assert assistant.post("/login", data=form).headers["location"] == html.unescape(back)


@pytest.mark.parametrize(
    "address",
    [
        "https://evil.example",
        "//evil.example",
        "/\\evil.example",
        "/\t/evil.example",
        "\\\\evil",
        "x",
    ],
)
def test_sign_in_never_leads_to_another_website(admin: TestClient, address: str) -> None:
    assert admin.post("/login", data=ADMIN | {"next": address}).headers["location"] == "/"


def test_list_that_refreshes_itself_does_not_show_the_sign_in(builder: TestClient) -> None:
    builder.cookies.clear()
    response = builder.get("/knowledge/1/files", headers={"HX-Request": "true"})
    # Loads the page again, which then leads to the sign-in and back.
    assert response.headers["hx-refresh"] == "true"
    assert response.text == ""


def test_only_admins_see_the_tabs_for_accounts_and_backup(admin: TestClient) -> None:
    ben = join(admin, "Ben")
    for address in ("/accounts", "/backup"):
        assert f'href="{address}"' in admin.get("/account").text
        assert f'href="{address}"' not in ben.get("/account").text


def test_builder_cannot_use_what_is_for_admins(builder: TestClient) -> None:
    ben = join(builder, "Ben")
    refused = set()
    for method, path in private_requests(builder):
        if not path.startswith("/logout") and ben.request(method, path).status_code == 403:
            refused.add(path)
    paths = {path for _, path in private_requests(builder)}
    for_admins = {path for path in paths if re.match(r"/(models|backup|accounts)\b", path)}
    assert refused == for_admins
    assert "/accounts/1/delete" in refused and "/models/langfuse" in refused
    assert "Only admins can do this" in ben.get("/models").text
    assert "/models" not in ben.get("/").text and "/backup" not in ben.get("/").text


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
    stored = stored_data(config)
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


def test_browser_keeps_the_fonts(visitor: TestClient) -> None:
    """Fonts that are checked again on each page arrive late, and the text jumps."""
    font = "/static/fonts/inter.woff2"
    assert "max-age=31536000" in visitor.get(font).headers["cache-control"]
    assert f'rel="preload" href="{font}"' in visitor.get("/setup").text
    assert visitor.get("/static/fonts/none.woff2").headers["cache-control"] == "no-cache"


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


def test_other_names_are_not_paused(admin: TestClient) -> None:
    ben = join(admin, "Ben")
    for _ in range(service.MAX_FAILURES):
        admin.post("/login", data={"username": " BEN ", "password": "wrong"})
        admin.post("/login", data={"username": "nobody", "password": "wrong"})
    for name in ("Ben", "nobody"):
        form = {"username": name, "password": "password of Ben"}
        assert "Too many failed attempts" in admin.post("/login", data=form).text
    assert admin.post("/login", data=ADMIN).status_code == 303
    assert ben.get("/").status_code == 200


@pytest.mark.parametrize("name", ["ada\0", "a\0da", "ada\u200b", "ada" + " " * 80 + "x"])
def test_other_spellings_do_not_avoid_the_pause(admin: TestClient, name: str) -> None:
    for _ in range(service.MAX_FAILURES):
        admin.post("/login", data={"username": "ada", "password": "wrong"})
    response = admin.post("/login", data={**ADMIN, "username": name})
    assert response.status_code == 400
    assert "not correct" in response.text


@pytest.mark.parametrize("action", ["off", "link", "delete"])
def test_access_that_ends_during_the_password_check_stays_ended(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    ben = join(admin, "Ben")
    check = service._check_password

    def slow_check(*args: Any) -> Row | None:
        account = check(*args)
        if action == "off":
            admin.post("/accounts/2", data={"action": "off"})
        elif action == "delete":
            admin.post("/accounts/2/delete")
        else:
            token = link_token(admin.post("/accounts/2/link").text)
            other = TestClient(admin.app, follow_redirects=False)
            other.post("/join", data={"token": token, "password": "chosen after a reset"})
        return account

    old = "password of Ben"
    monkeypatch.setattr(service, "_check_password", slow_check)
    if action == "link":
        # Someone who still holds a session cannot undo the reset either.
        changed = ben.post("/account", data={"current": old, "password": "chosen by a thief"})
        assert changed.status_code == 400
        assert ben.get("/").status_code == 303
    response = ben.post("/login", data={"username": "Ben", "password": old})
    assert response.status_code == 400
    assert ben.get("/").status_code == 303


def test_guard_remembers_a_limited_number_of_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "MAX_NAMES", 2)
    guard = service.SignInGuard()
    for name in ("a", "b", "a", "c"):
        guard.add_failure(name)
    assert guard._names.keys() == {"a", "c"}


def test_link_works_once(admin: TestClient) -> None:
    page = admin.post("/accounts", data={"username": "Ben & Co"}).text
    assert "/join#name=Ben+%26+Co&amp;token=" in page
    token = link_token(page)
    assert "Has not joined yet" in admin.get("/accounts").text
    admin.cookies.clear()
    assert "token" in admin.get("/join").text
    assert "not correct" in admin.post("/login", data={"username": "Ben & Co"}).text
    short = admin.post("/join", data={"token": token, "password": "short"})
    # The form can be sent again.
    assert short.status_code == 400
    assert "at least 12" in short.text and token in short.text and "Ben &amp; Co" in short.text
    form = {"token": token, "password": "a long password"}
    assert admin.post("/join", data=form).headers["location"] == "/"
    assert "Ben &amp; Co" in admin.get("/").text
    assert "does not work any more" in admin.post("/join", data=form).text


def test_link_ends(admin: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    first = link_token(admin.post("/accounts", data={"username": "Ben"}).text)
    second = link_token(admin.post("/accounts/2/link").text)
    form = {"password": "a long password"}
    assert admin.post("/join", data=form | {"token": first}).status_code == 400
    assert admin.post("/join", data=form).status_code == 400
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + service.LINK_DAYS * 24 * 3600 + 1)
    assert admin.post("/join", data=form | {"token": second}).status_code == 400


def test_link_is_not_stored_as_plain_text(admin: TestClient, config: Config) -> None:
    token = link_token(admin.post("/accounts", data={"username": "Ben"}).text)
    stored = stored_data(config)
    assert b"Ben" in stored and token.encode() not in stored


def test_password_reset_signs_out_everywhere(admin: TestClient) -> None:
    ben = join(admin, "Ben")
    token = link_token(admin.post("/accounts/2/link").text)
    assert ben.get("/").status_code == 200
    form = {"token": token, "password": "another password"}
    admin.cookies.clear()
    assert admin.post("/join", data=form).status_code == 303
    assert ben.get("/").headers["location"] == "/login"
    old = {"username": "Ben", "password": "password of Ben"}
    assert ben.post("/login", data=old).status_code == 400
    assert ben.post("/login", data=old | {"password": "another password"}).status_code == 303


def test_account_is_turned_off_and_on(admin: TestClient) -> None:
    ben = join(admin, "Ben")
    token = link_token(admin.post("/accounts/2/link").text)
    cookies = dict(ben.cookies)
    assert admin.post("/accounts/2", data={"action": "off"}).status_code == 303
    assert "Turned off" in admin.get("/accounts").text
    assert ben.get("/").headers["location"] == "/login"
    form = {"username": "Ben", "password": "password of Ben"}
    assert "turned off" in ben.post("/login", data=form).text
    assert "not correct" in ben.post("/login", data=form | {"password": "wrong"}).text
    assert ben.post("/join", data=form | {"token": token}).status_code == 400
    assert "Turn this account on first" in admin.post("/accounts/2/link").text

    assert admin.post("/accounts/2", data={"action": "on"}).status_code == 303
    ben.cookies.update(cookies)
    assert ben.get("/").headers["location"] == "/login"
    assert ben.post("/login", data=form).status_code == 303


def test_account_is_deleted(admin: TestClient) -> None:
    ben = join(admin, "Ben")
    assert admin.post("/accounts/2/delete").headers["location"] == "/accounts"
    assert ben.get("/").headers["location"] == "/login"
    assert "Ben" not in admin.get("/accounts").text
    assert admin.get("/accounts/2").status_code == 404


def test_role_changes_at_once(admin: TestClient) -> None:
    ben = join(admin, "Ben")
    assert ben.get("/accounts").status_code == 403
    admin.post("/accounts/2", data={"action": "admin"})
    assert ben.get("/accounts").status_code == 200
    ben.post("/accounts/1", data={"action": "builder"})
    assert admin.get("/accounts").status_code == 403


@pytest.mark.parametrize(
    ("path", "form"), [("", {"action": "builder"}), ("", {"action": "off"}), ("/delete", {})]
)
def test_an_admin_who_can_sign_in_always_stays(
    admin: TestClient, path: str, form: dict[str, str]
) -> None:
    # This one has no password yet.
    admin.post("/accounts", data={"username": "Ben", "role": "admin"})
    response = admin.post(f"/accounts/1{path}", data=form)
    assert response.status_code == 400
    assert "only admin who can sign in" in response.text
    assert admin.get("/accounts").status_code == 200


@pytest.mark.parametrize(
    ("name", "message"),
    [("ADA", "already an account"), (" ", "1 to 64"), ("x" * 65, "1 to 64"), ("a\0b", "1 to 64")],
)
def test_bad_usernames_are_explained(admin: TestClient, name: str, message: str) -> None:
    response = admin.post("/accounts", data={"username": name})
    assert response.status_code == 400
    assert message in response.text


def test_own_password_is_changed(admin: TestClient) -> None:
    assert isinstance(admin.app, FastAPI)
    other = TestClient(admin.app, follow_redirects=False)
    other.post("/login", data=ADMIN)
    form = {"current": "wrong", "password": "another password"}
    assert "current password is not correct" in admin.post("/account", data=form).text
    form["current"] = ADMIN["password"]
    assert "at least 12" in admin.post("/account", data=form | {"password": "short"}).text
    assert other.get("/account").status_code == 200

    response = admin.post("/account", data=form)
    assert "password is changed" in admin.get(response.headers["location"]).text
    assert other.get("/account").headers["location"] == "/login?next=%2Faccount"
    assert other.post("/login", data=ADMIN).status_code == 400
    assert other.post("/login", data=ADMIN | {"password": form["password"]}).status_code == 303


def test_sign_out_everywhere(admin: TestClient) -> None:
    assert isinstance(admin.app, FastAPI)
    other = TestClient(admin.app, follow_redirects=False)
    other.post("/login", data=ADMIN)
    assert other.post("/logout/everywhere").headers["location"] == "/login"
    assert admin.get("/").headers["location"] == "/login"
