"""The page with the labels of a knowledge base."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts.routes import SignedIn, require_account
from ragitup.db import Connection, Row
from ragitup.forms import FormError
from ragitup.knowledge import label_store, labels, store
from ragitup.knowledge.routes import Base, Text
from ragitup.sharing import opened
from ragitup.web import Db, templates

router = APIRouter(dependencies=[Depends(require_account)])


def get_label(db: Db, account: SignedIn, label_id: int) -> Row:
    return opened(label_store.get_label(db, label_id), account)


Label = Annotated[Row, Depends(get_label)]


@router.get("/knowledge/{base_id}/labels")
def show_labels(request: Request, db: Db, base: Base) -> Response:
    return _page(request, db, base)


@router.post("/knowledge/{base_id}/labels")
def add_label(
    request: Request,
    db: Db,
    base: Base,
    name: Text = "",
    kind: Text = "",
    options: Text = "",
    description: Text = "",
    written: Text = "",
) -> Response:
    form = {
        "name": name,
        "kind": kind,
        "options": options,
        "description": description,
        "written": written,
    }
    try:
        labels.save_label(db, base["id"], None, **form)
    except FormError as error:
        return _page(request, db, base, error=str(error), new=form)
    return _go(base["id"])


@router.post("/labels/{label_id}")
def change_label(
    request: Request,
    db: Db,
    label: Label,
    name: Text = "",
    options: Text = "",
    description: Text = "",
    written: Text = "",
) -> Response:
    form = {"name": name, "options": options, "description": description, "written": written}
    base_id = label["knowledge_base_id"]
    try:
        labels.save_label(db, base_id, label, kind=label["kind"], **form)
    except FormError as error:
        base = store.get_knowledge_base(db, base_id) or {}
        return _page(request, db, base, error=str(error), edited={label["id"]: form})
    return _go(base_id)


@router.post("/labels/{label_id}/delete")
def delete_label(db: Db, label: Label) -> Response:
    label_store.delete_label(db, label["id"])
    return _go(label["knowledge_base_id"])


def _go(base_id: int) -> Response:
    return RedirectResponse(f"/knowledge/{base_id}/labels", status_code=303)


def _page(request: Request, db: Connection, base: Row, **context: Any) -> Response:
    context |= {
        "base": base,
        "labels": label_store.list_labels(db, base["id"]),
        "kinds": labels.KINDS,
        "section": "/knowledge",
    }
    context.setdefault("new", {"kind": "choice"})
    context.setdefault("edited", {})
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "labels.html", context, status_code=status)
