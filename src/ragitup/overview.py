from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from ragitup.accounts.routes import require_account
from ragitup.retrieval.index import is_reachable
from ragitup.web import templates

router = APIRouter(dependencies=[Depends(require_account)])


@router.get("/")
def show_overview(request: Request) -> Response:
    state = request.app.state
    context = {"search_ready": is_reachable(state.http, state.config.qdrant_url)}
    return templates.TemplateResponse(request, "overview.html", context)
