"""The pages where admins manage the accounts."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts import service, store
from ragitup.accounts.routes import require_admin
from ragitup.db import Connection, Row
from ragitup.web import Db, templates

router = APIRouter(prefix="/accounts", dependencies=[Depends(require_admin)])


def get_account(db: Db, account_id: int) -> Row:
    account = store.get_account(db, account_id)
    if account is None:
        raise HTTPException(404)
    return account


Chosen = Annotated[Row, Depends(get_account)]


@router.get("")
def show_accounts(request: Request, db: Db) -> Response:
    return _list(request, db)


@router.post("")
def add_account(
    request: Request,
    db: Db,
    username: Annotated[str, Form()] = "",
    role: Annotated[str, Form()] = "builder",
) -> Response:
    try:
        account_id = service.add_account(db, username, role == "admin")
    except service.AccountError as error:
        return _list(request, db, error=str(error), username=username, role=role)
    return _with_link(request, db, account_id)


@router.get("/{account_id}")
def show_account(request: Request, account: Chosen) -> Response:
    return _page(request, account)


@router.post("/{account_id}")
def change_account(
    request: Request, db: Db, account: Chosen, action: Annotated[str, Form()] = ""
) -> Response:
    account_id = account["id"]
    try:
        match action:
            case "admin" | "builder":
                service.set_admin(db, account_id, action == "admin")
            case "on" | "off":
                service.set_disabled(db, account_id, action == "off")
            case _:
                raise HTTPException(400)
    except service.AccountError as error:
        return _page(request, account, error=str(error))
    return RedirectResponse(f"/accounts/{account_id}", status_code=303)


@router.post("/{account_id}/link")
def new_link(request: Request, db: Db, account: Chosen) -> Response:
    if account["disabled"]:
        return _page(request, account, error="Turn this account on first.")
    return _with_link(request, db, account["id"])


@router.post("/{account_id}/delete")
def delete_account(request: Request, db: Db, account: Chosen) -> Response:
    try:
        service.delete_account(db, account["id"])
    except service.AccountError as error:
        return _page(request, account, error=str(error))
    return RedirectResponse("/accounts", status_code=303)


def _list(request: Request, db: Connection, **context: Any) -> Response:
    context["accounts"] = store.list_accounts(db)
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "accounts.html", context, status_code=status)


def _with_link(request: Request, db: Connection, account_id: int) -> Response:
    """Show a new link, which is the only time that anyone sees it."""
    link = f"{request.base_url}join"
    return _page(
        request, get_account(db, account_id), link=link, token=service.create_link(db, account_id)
    )


def _page(request: Request, account: Row, **context: Any) -> Response:
    context |= {"account": account, "days": service.LINK_DAYS}
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "account.html", context, status_code=status)
