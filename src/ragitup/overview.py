from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from ragitup.accounts.routes import require_account
from ragitup.assistants.service import MAX_QUESTION
from ragitup.assistants.store import list_assistants
from ragitup.knowledge.store import list_failed_documents, list_knowledge_bases
from ragitup.providers import store as providers
from ragitup.web import Db, templates

router = APIRouter(dependencies=[Depends(require_account)])


@router.get("/")
def show_overview(request: Request, db: Db) -> Response:
    account_id = request.state.account["id"]
    connections = providers.list_connections(db)
    context = {
        "search_ready": request.app.state.tools.index.is_reachable(),
        "connected": bool(connections),
        "connections": connections,
        "models_chosen": bool(providers.get_default_models(db)),
        "has_files": any(base["files"] for base in list_knowledge_bases(db, account_id)),
        "assistants": list_assistants(db, account_id),
        "failed": list_failed_documents(db, account_id, limit=5),
        "max_question": MAX_QUESTION,
    }
    return templates.TemplateResponse(request, "overview.html", context)
