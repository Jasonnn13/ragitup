from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from ragitup.accounts.routes import require_account
from ragitup.assistants.store import list_assistants
from ragitup.knowledge.store import list_knowledge_bases
from ragitup.providers import store as providers
from ragitup.web import Db, templates

router = APIRouter(dependencies=[Depends(require_account)])


@router.get("/")
def show_overview(request: Request, db: Db) -> Response:
    context = {
        "search_ready": request.app.state.tools.index.is_reachable(),
        "connected": providers.get_provider(db) is not None,
        "models_chosen": bool(providers.get_default_models(db)),
        "has_files": any(base["files"] for base in list_knowledge_bases(db)),
        "has_assistant": bool(list_assistants(db)),
    }
    return templates.TemplateResponse(request, "overview.html", context)
