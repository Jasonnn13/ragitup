from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts.routes import require_account
from ragitup.providers import service, store
from ragitup.providers.openrouter import ProviderError
from ragitup.web import Db, templates

NOTICES = {
    "connected": "Connection saved.",
    "working": "OpenRouter accepted the saved key.",
    "chosen": "Default models saved.",
}

router = APIRouter(prefix="/models", dependencies=[Depends(require_account)])


@router.get("")
def show_models(request: Request, db: Db, notice: str = "") -> Response:
    return _page(request, db, notice=NOTICES.get(notice))


@router.post("/connection")
def save_connection(
    request: Request,
    db: Db,
    name: Annotated[str, Form()] = "",
    api_key: Annotated[str, Form()] = "",
) -> Response:
    state = request.app.state
    try:
        service.connect(db, state.vault, state.http, name, api_key)
    except ProviderError as error:
        return _page(request, db, connection_error=str(error), name=name)
    return RedirectResponse("/models?notice=connected", status_code=303)


@router.post("/connection/test")
def test_connection(request: Request, db: Db) -> Response:
    state = request.app.state
    try:
        service.open_saved(db, state.vault, state.http).check_key()
    except ProviderError as error:
        return _page(request, db, connection_error=str(error))
    return RedirectResponse("/models?notice=working", status_code=303)


@router.post("/defaults")
def save_defaults(
    request: Request,
    db: Db,
    llm: Annotated[str, Form()] = "",
    embedding: Annotated[str, Form()] = "",
    rerank: Annotated[str, Form()] = "",
) -> Response:
    state = request.app.state
    chosen = {"llm": llm, "embedding": embedding, "rerank": rerank}
    try:
        available = service.list_models(service.open_saved(db, state.vault, state.http))
        service.choose_default_models(db, available, chosen)
    except ProviderError as error:
        return _page(request, db, models_error=str(error), chosen=chosen)
    return RedirectResponse("/models?notice=chosen", status_code=303)


@router.post("/defaults/test")
def test_defaults(
    request: Request,
    db: Db,
    llm: Annotated[str, Form()] = "",
    embedding: Annotated[str, Form()] = "",
    rerank: Annotated[str, Form()] = "",
) -> Response:
    """Try the models in the form without saving them."""
    state = request.app.state
    chosen = {"llm": llm, "embedding": embedding, "rerank": rerank}
    try:
        client = service.open_saved(db, state.vault, state.http)
        problems = service.try_models(client, service.list_models(client), chosen)
    except ProviderError as error:
        return _page(request, db, models_error=str(error), chosen=chosen)
    return _page(request, db, chosen=chosen, problems=problems)


def _page(request: Request, db: Db, **context: Any) -> Response:
    """Show the page. An error in the context makes it a 400 response."""
    failed = "connection_error" in context or "models_error" in context
    provider = store.get_provider(db)
    context.setdefault("name", provider["name"] if provider else "OpenRouter")
    context.setdefault("chosen", store.get_default_models(db))
    context |= {"connected": provider is not None, "labels": service.LABELS}
    if provider is not None:
        state = request.app.state
        try:
            router_client = service.open_saved(db, state.vault, state.http)
            context["available"] = service.list_models(router_client)
        except ProviderError as error:
            context.setdefault("models_error", str(error))
    status = 400 if failed else 200
    return templates.TemplateResponse(request, "models.html", context, status_code=status)
