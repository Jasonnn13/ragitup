from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts import service, store
from ragitup.web import Db, RedirectTo, templates

SESSION_COOKIE = "ragitup_session"

public = APIRouter()


def require_account(request: Request, db: Db) -> None:
    username = service.signed_in_username(db, request.cookies.get(SESSION_COOKIE))
    if username is None:
        raise RedirectTo("/login" if store.account_exists(db) else "/setup")
    request.state.username = username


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
        created = service.create_admin(db, username, password)
    except service.AccountError as error:
        context = {"min": service.MIN_PASSWORD, "username": username, "error": str(error)}
        return templates.TemplateResponse(request, "setup.html", context, status_code=400)
    if not created:
        raise RedirectTo("/login")
    return _start_session(request, service.sign_in(db, username, password))


@public.get("/login")
def show_login(request: Request, db: Db) -> Response:
    if not store.account_exists(db):
        raise RedirectTo("/setup")
    return templates.TemplateResponse(request, "login.html")


@public.post("/login")
def log_in(
    request: Request,
    db: Db,
    username: Annotated[str, Form()] = "",
    password: Annotated[str, Form()] = "",
) -> Response:
    try:
        token = service.sign_in(db, username, password)
    except service.AccountError as error:
        context = {"username": username, "error": str(error)}
        return templates.TemplateResponse(request, "login.html", context, status_code=400)
    return _start_session(request, token)


@private.post("/logout")
def log_out(request: Request, db: Db) -> Response:
    service.sign_out(db, request.cookies[SESSION_COOKIE])
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE)
    return response


def _start_session(request: Request, token: str) -> Response:
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=service.SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
    )
    return response
