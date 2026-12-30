"""The pages on which people create and revoke keys, with examples for their programs."""

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts.routes import SignedIn, require_account
from ragitup.api import service, store
from ragitup.api.store import ASSISTANT, KNOWLEDGE_BASE
from ragitup.assistants.routes import Assistant
from ragitup.db import Connection, Row
from ragitup.forms import FormError
from ragitup.knowledge.routes import Base
from ragitup.sharing import is_owner
from ragitup.web import Db, templates

router = APIRouter(dependencies=[Depends(require_account)])

Text = Annotated[str, Form()]


@router.get("/assistants/{assistant_id}/api")
def show_assistant_keys(request: Request, db: Db, assistant: Assistant) -> Response:
    return _page(request, db, ASSISTANT, assistant)


@router.post("/assistants/{assistant_id}/api")
def add_assistant_key(
    request: Request, db: Db, assistant: Assistant, name: Text = "", last_day: Text = ""
) -> Response:
    return _add(request, db, ASSISTANT, assistant, name, last_day)


@router.post("/assistants/{assistant_id}/api/{key_id}/delete")
def delete_assistant_key(db: Db, account: SignedIn, assistant: Assistant, key_id: int) -> Response:
    _delete(db, account, ASSISTANT, assistant, key_id)
    return RedirectResponse(f"/assistants/{assistant['id']}/api", status_code=303)


@router.get("/knowledge/{base_id}/api")
def show_base_keys(request: Request, db: Db, base: Base) -> Response:
    return _page(request, db, KNOWLEDGE_BASE, base)


@router.post("/knowledge/{base_id}/api")
def add_base_key(
    request: Request, db: Db, base: Base, name: Text = "", last_day: Text = ""
) -> Response:
    return _add(request, db, KNOWLEDGE_BASE, base, name, last_day)


@router.post("/knowledge/{base_id}/api/{key_id}/delete")
def delete_base_key(db: Db, account: SignedIn, base: Base, key_id: int) -> Response:
    _delete(db, account, KNOWLEDGE_BASE, base, key_id)
    return RedirectResponse(f"/knowledge/{base['id']}/api", status_code=303)


def _add(
    request: Request, db: Connection, column: str, item: Row, name: str, last_day: str
) -> Response:
    account = request.state.account
    try:
        token = service.create_key(db, account, column, item["id"], name, last_day)
    except FormError as error:
        form = {"name": name, "last_day": last_day}
        return _page(request, db, column, item, error=str(error), form=form)
    return _page(request, db, column, item, token=token)


def _delete(db: Connection, account: Row, column: str, item: Row, key_id: int) -> None:
    key = store.get_key(db, column, item["id"], key_id)
    if key is None:
        raise HTTPException(404)
    if key["account_id"] != account["id"] and not is_owner(item, account):
        raise HTTPException(403, "Only the owner and the creator of a key can do this")
    store.delete_key(db, key_id)


def _page(request: Request, db: Connection, column: str, item: Row, **context: object) -> Response:
    kind = "assistant" if column == ASSISTANT else "base"
    context |= {
        kind: item,
        "item": item,
        "root": f"/{'assistants' if column == ASSISTANT else 'knowledge'}/{item['id']}/api",
        "keys": store.list_keys(db, column, item["id"], int(time.time())),
        "address": f"{request.base_url}api/v1",
    }
    context.setdefault("form", {"name": "", "last_day": ""})
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "api_keys.html", context, status_code=status)
