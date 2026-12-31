from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts.routes import require_admin
from ragitup.db import Row
from ragitup.forms import FormError
from ragitup.providers import service, store
from ragitup.providers.catalog import MORE, PROVIDERS, WELL_KNOWN
from ragitup.providers.client import ProviderError
from ragitup.providers.models import LABELS
from ragitup.providers.service import ConnectionForm
from ragitup.tracing.store import get_settings
from ragitup.web import Db, templates
from ragitup.websearch.store import get_key

PROBLEMS = (FormError, ProviderError)
NOTICES = {
    "connected": "Connection saved.",
    "deleted": "Connection deleted.",
    "chosen": "Default models saved.",
}
CONNECTION_NOTICES = {
    "saved": "Connection saved.",
    "working": "The connection works.",
    "models": "The list of models was changed.",
}

router = APIRouter(prefix="/models", dependencies=[Depends(require_admin)])


def get_connection(db: Db, connection_id: int) -> Row:
    connection = store.get_connection(db, connection_id)
    if connection is None:
        raise HTTPException(404)
    return connection


Connection = Annotated[Row, Depends(get_connection)]
Fields = Annotated[ConnectionForm, Form()]
Text = Annotated[str, Form()]


@router.get("")
def show_models(request: Request, db: Db, notice: str = "") -> Response:
    return _page(request, db, notice=NOTICES.get(notice))


@router.get("/new")
def show_providers(request: Request) -> Response:
    context = {"well_known": WELL_KNOWN, "more": MORE}
    return templates.TemplateResponse(request, "providers.html", context)


@router.get("/new/{kind}")
def show_new_connection(request: Request, db: Db, kind: str) -> Response:
    if kind not in PROVIDERS:
        raise HTTPException(404)
    return _new_page(request, kind, service.new_form(db, kind))


@router.post("/new/{kind}")
def add_connection(request: Request, db: Db, kind: str, form: Fields) -> Response:
    if kind not in PROVIDERS:
        raise HTTPException(404)
    state = request.app.state
    try:
        service.save_connection(db, state.vault, state.http, kind, None, form)
    except PROBLEMS as error:
        return _new_page(request, kind, form, error=str(error))
    return RedirectResponse("/models?notice=connected", status_code=303)


@router.get("/connections/{connection_id}")
def show_connection(request: Request, db: Db, connection: Connection, notice: str = "") -> Response:
    return _connection_page(request, db, connection, notice=CONNECTION_NOTICES.get(notice))


@router.post("/connections/{connection_id}")
def change_connection(request: Request, db: Db, connection: Connection, form: Fields) -> Response:
    state = request.app.state
    try:
        service.save_connection(db, state.vault, state.http, connection["kind"], connection, form)
    except PROBLEMS as error:
        return _connection_page(request, db, connection, form=form, error=str(error))
    return _to_connection(connection, "saved")


@router.post("/connections/{connection_id}/test")
def test_connection(request: Request, db: Db, connection: Connection) -> Response:
    """Test the saved connection, not what is in the form."""
    try:
        service.test_connection(connection, request.app.state.vault, request.app.state.http)
    except ProviderError as error:
        return _connection_page(request, db, connection, error=str(error))
    return _to_connection(connection, "working")


@router.post("/connections/{connection_id}/models")
def change_models(
    request: Request,
    db: Db,
    connection: Connection,
    action: Text = "",
    type: Text = "",
    model: Text = "",
) -> Response:
    if action == "remove":
        store.remove_model(db, connection["id"], type, model)
    else:
        try:
            service.add_model(db, connection, type, model)
        except FormError as error:
            return _connection_page(request, db, connection, error=str(error))
    return _to_connection(connection, "models")


@router.post("/connections/{connection_id}/delete")
def delete_connection(request: Request, db: Db, connection: Connection) -> Response:
    try:
        service.delete_connection(db, request.state.account, connection)
    except FormError as error:
        return _connection_page(request, db, connection, error=str(error))
    return RedirectResponse("/models?notice=deleted", status_code=303)


@router.post("/defaults")
def save_defaults(
    request: Request,
    db: Db,
    llm: Text = "",
    embedding: Text = "",
    rerank: Text = "",
    picture: Text = "",
) -> Response:
    state = request.app.state
    chosen = {"llm": llm, "embedding": embedding, "rerank": rerank, "picture": picture}
    try:
        models = service.open_saved(db, state.vault, state.http)
        service.choose_default_models(db, models, chosen)
    except PROBLEMS as error:
        return _page(request, db, error=str(error), chosen=chosen)
    return RedirectResponse("/models?notice=chosen", status_code=303)


@router.post("/defaults/test")
def test_defaults(
    request: Request,
    db: Db,
    llm: Text = "",
    embedding: Text = "",
    rerank: Text = "",
    picture: Text = "",
) -> Response:
    """Try the models in the form without saving them."""
    state = request.app.state
    chosen = {"llm": llm, "embedding": embedding, "rerank": rerank, "picture": picture}
    try:
        results = service.try_models(service.open_saved(db, state.vault, state.http), chosen)
    except PROBLEMS as error:
        return _page(request, db, error=str(error), chosen=chosen)
    return _page(request, db, chosen=chosen, results=results)


def _to_connection(connection: Row, notice: str) -> Response:
    url = f"/models/connections/{connection['id']}?notice={notice}"
    return RedirectResponse(url, status_code=303)


def _page(request: Request, db: Db, **context: Any) -> Response:
    """Show the page. An error in the context makes it a 400 response."""
    state = request.app.state
    connections = store.list_connections(db)
    context.setdefault("chosen", store.get_default_models(db))
    context |= {
        "connections": [(item, service.masked_key(item, state.vault)) for item in connections],
        "providers": PROVIDERS,
        "well_known": WELL_KNOWN,
        "labels": LABELS,
        "langfuse": get_settings(db) is not None,
        "web_connected": get_key(db) is not None,
        "chosen_labels": {
            name: store.model_label(db, model) for name, model in context["chosen"].items()
        },
    }
    if connections:
        models = service.open_saved(db, state.vault, state.http)
        context["available"], context["problems"] = models.offered()
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "models.html", context, status_code=status)


def _new_page(request: Request, kind: str, form: ConnectionForm, **context: Any) -> Response:
    context |= {"kind": kind, "provider": PROVIDERS[kind], "form": form}
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "connection_new.html", context, status_code=status)


def _connection_page(request: Request, db: Db, connection: Row, **context: Any) -> Response:
    state = request.app.state
    models = service.open_saved(db, state.vault, state.http)
    available, problem = models.of_connection(connection["id"])
    context.setdefault("form", connection)
    added = [row for row in store.list_added_models(db) if row["provider_id"] == connection["id"]]
    context |= {
        "connection": connection,
        "provider": PROVIDERS[connection["kind"]],
        "key": service.masked_key(connection, state.vault),
        "available": available,
        "added": added,
        "problem": problem,
        "labels": LABELS,
    }
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "connection.html", context, status_code=status)
