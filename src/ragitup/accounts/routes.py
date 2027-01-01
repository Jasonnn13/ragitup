import re
import time
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts import service, store
from ragitup.api.store import list_own_keys
from ragitup.db import Connection, Row
from ragitup.web import Db, RedirectTo, templates

SESSION_COOKIE = "ragitup_session"
# Browsers read "//name" and "/\name" as another website, and leave out tabs and line breaks.
_OWN_PAGE = re.compile(r"/(?![/\\])[!-\[\]-~]*")

public = APIRouter()


def require_account(request: Request, db: Db) -> Row:
    account = service.signed_in_account(db, request.cookies.get(SESSION_COOKIE))
    if account is None:
        raise RedirectTo(_login_url(request) if store.account_exists(db) else "/setup")
    # For the head of every page.
    request.state.account = account
    return account


SignedIn = Annotated[Row, Depends(require_account)]


def require_admin(account: SignedIn) -> None:
    if not account["is_admin"]:
        raise HTTPException(403, "Only admins can do this")


private = APIRouter(dependencies=[Depends(require_account)])


@public.get("/setup")
def show_setup(request: Request, db: Db) -> Response:
    if store.account_exists(db):
        raise RedirectTo("/login")
    return templates.TemplateResponse(request, "setup.html", {"min": service.MIN_PASSWORD})


@public.post("/setup")
def set_up(
    request: Request,
    db: Db,
    username: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
) -> Response:
    try:
        token = service.create_admin(db, username, password)
    except service.AccountError as error:
        context = {"min": service.MIN_PASSWORD, "username": username, "error": str(error)}
        return templates.TemplateResponse(request, "setup.html", context, status_code=400)
    if token is None:
        raise RedirectTo("/login")
    return _start_session(request, token)


@public.get("/login")
def show_login(request: Request, db: Db, next: str = "") -> Response:
    if not store.account_exists(db):
        raise RedirectTo("/setup")
    return templates.TemplateResponse(request, "login.html", {"next": next})


@public.post("/login")
def log_in(
    request: Request,
    db: Db,
    username: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
    next: Annotated[str, Form()] = "",
) -> Response:
    try:
        token = service.sign_in(db, request.app.state.sign_in_guard, username, password)
    except service.AccountError as error:
        context = {"username": username, "next": next, "error": str(error)}
        return templates.TemplateResponse(request, "login.html", context, status_code=400)
    return _start_session(request, token, next if _OWN_PAGE.fullmatch(next) else "/")


@public.get("/join")
def show_join(request: Request) -> Response:
    # The browser keeps the token in the address to itself, and a script enters it in the form.
    return templates.TemplateResponse(request, "join.html", {"min": service.MIN_PASSWORD})


@public.post("/join")
def join(
    request: Request,
    db: Db,
    token: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
) -> Response:
    context: dict[str, object] = {"min": service.MIN_PASSWORD}
    try:
        context |= {"username": service.link_account(db, token)["username"], "token": token}
        session = service.use_link(db, token, password)
    except service.AccountError as error:
        context["error"] = str(error)
        return templates.TemplateResponse(request, "join.html", context, status_code=400)
    return _start_session(request, session)


@private.get("/account")
def show_own_account(request: Request, db: Db, changed: bool = False) -> Response:
    return _own_account(request, db, changed=changed)


@private.post("/account")
def change_password(
    request: Request,
    db: Db,
    account: SignedIn,
    current: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
) -> Response:
    guard = request.app.state.sign_in_guard
    try:
        token = service.change_password(db, guard, account, current, password)
    except service.AccountError as error:
        return _own_account(request, db, error=str(error))
    return _start_session(request, token, "/account?changed=1")


@private.post("/logout/everywhere")
def log_out_everywhere(db: Db, account: SignedIn) -> Response:
    with db.transaction():
        store.delete_access(db, account["id"])
    return _signed_out()


@private.post("/logout")
def log_out(request: Request, db: Db) -> Response:
    service.sign_out(db, request.cookies[SESSION_COOKIE])
    return _signed_out()


def _login_url(request: Request) -> str:
    """Return the address of the sign-in, which leads back to the page that was asked for."""
    page = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return (
        f"/login?next={quote(page, safe='')}"
        if request.method == "GET" and page != "/"
        else "/login"
    )


def _signed_out() -> Response:
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE)
    return response


def _own_account(request: Request, db: Connection, **context: object) -> Response:
    keys = list_own_keys(db, request.state.account["id"], int(time.time()))
    context |= {"min": service.MIN_PASSWORD, "keys": keys}
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "own_account.html", context, status_code=status)


def _start_session(request: Request, token: str, url: str = "/") -> Response:
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=service.SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return response
