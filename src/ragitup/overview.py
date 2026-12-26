from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from ragitup.accounts.routes import require_account
from ragitup.providers import store as providers
from ragitup.retrieval.index import is_reachable
from ragitup.web import Db, templates

router = APIRouter(dependencies=[Depends(require_account)])


@router.get("/")
def show_overview(request: Request, db: Db) -> Response:
    state = request.app.state
    context = {
        "search_ready": is_reachable(state.http, state.config.qdrant_url),
        "connected": providers.get_provider(db) is not None,
        "models_chosen": bool(providers.get_default_models(db)),
    }
    return templates.TemplateResponse(request, "overview.html", context)
