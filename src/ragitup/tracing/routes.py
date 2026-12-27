from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts.routes import require_account
from ragitup.db import Connection
from ragitup.forms import FormError
from ragitup.tracing import service, store
from ragitup.tracing.langfuse import LangfuseError
from ragitup.tracing.service import LangfuseForm
from ragitup.web import Db, templates

NOTICES = {
    "saved": "Langfuse is connected. New questions appear there.",
    "deleted": "Langfuse is disconnected. Nothing more is sent there.",
}

router = APIRouter(prefix="/models/langfuse", dependencies=[Depends(require_account)])


@router.get("")
def show_settings(request: Request, db: Db, notice: str = "") -> Response:
    return _page(request, db, notice=NOTICES.get(notice))


@router.post("")
def save_settings(request: Request, db: Db, form: Annotated[LangfuseForm, Form()]) -> Response:
    state = request.app.state
    try:
        service.save(db, state.vault, state.http, form)
    except (FormError, LangfuseError) as error:
        return _page(request, db, form=form, error=str(error))
    state.tools.tracer.problem = ""
    return RedirectResponse("/models/langfuse?notice=saved", status_code=303)


@router.post("/test")
def test_settings(request: Request, db: Db) -> Response:
    """Test the saved keys, not what is in the form."""
    state = request.app.state
    settings = store.get_settings(db)
    if settings is None:
        raise HTTPException(404)
    try:
        project = service.open_langfuse(settings, state.vault, state.http).project()
    except LangfuseError as error:
        return _page(request, db, error=str(error))
    return _page(request, db, notice=f"The connection to the project “{project}” works.")


@router.post("/delete")
def delete_settings(request: Request, db: Db) -> Response:
    store.delete_settings(db)
    request.app.state.tools.tracer.problem = ""
    return RedirectResponse("/models/langfuse?notice=deleted", status_code=303)


def _page(request: Request, db: Connection, **context: Any) -> Response:
    state = request.app.state
    settings = store.get_settings(db)
    context.setdefault("form", settings or LangfuseForm())
    context["secret"] = service.masked_secret(settings, state.vault) if settings else ""
    context["problem"] = state.tools.tracer.problem if settings else ""
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "langfuse.html", context, status_code=status)
