from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts.routes import require_admin
from ragitup.db import Connection
from ragitup.forms import FormError
from ragitup.web import Db, templates
from ragitup.websearch import service, store
from ragitup.websearch.tavily import WebSearchError

NOTICES = {
    "saved": "Tavily is connected. Now turn on web search in the settings of an assistant.",
    "deleted": "Tavily is disconnected. No assistant can search the web.",
}

router = APIRouter(prefix="/models/web-search", dependencies=[Depends(require_admin)])


@router.get("")
def show_settings(request: Request, db: Db, notice: str = "") -> Response:
    return _page(request, db, notice=NOTICES.get(notice))


@router.post("")
def save_settings(request: Request, db: Db, api_key: Annotated[str, Form()] = "") -> Response:
    state = request.app.state
    try:
        service.save(db, state.vault, state.http, api_key)
    except (FormError, WebSearchError) as error:
        return _page(request, db, error=str(error))
    return RedirectResponse("/models/web-search?notice=saved", status_code=303)


@router.post("/test")
def test_settings(request: Request, db: Db) -> Response:
    state = request.app.state
    try:
        service.open_tavily(db, state.vault, state.http).check()
    except WebSearchError as error:
        return _page(request, db, error=str(error))
    return _page(request, db, notice="The saved API key works.")


@router.post("/delete")
def delete_settings(request: Request, db: Db) -> Response:
    store.delete_key(db)
    return RedirectResponse("/models/web-search?notice=deleted", status_code=303)


def _page(request: Request, db: Connection, **context: Any) -> Response:
    context["key"] = service.masked_key(db, request.app.state.vault)
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "web_search.html", context, status_code=status)
