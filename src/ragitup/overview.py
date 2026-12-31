import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from ragitup.accounts.routes import require_account
from ragitup.assistants.service import MAX_QUESTION
from ragitup.assistants.store import list_assistants
from ragitup.knowledge.store import list_failed_documents, list_knowledge_bases
from ragitup.providers import store as providers
from ragitup.web import Db, templates

# The file storage refuses files while there is still some space, and the database needs some too.
LOW_SPACE_BYTES = 2 * 1024**3
LOW_SPACE_SHARE = 0.03

router = APIRouter(dependencies=[Depends(require_account)])


@router.get("/")
def show_overview(request: Request, db: Db) -> Response:
    account_id = request.state.account["id"]
    connections = providers.list_connections(db)
    bases = list_knowledge_bases(db, account_id)
    context = {
        "search_ready": request.app.state.tools.index.is_reachable(),
        "connected": bool(connections),
        "connections": connections,
        "models_chosen": bool(providers.get_default_models(db)),
        "has_files": any(base["files"] for base in bases),
        "bases": bases,
        "assistants": list_assistants(db, account_id),
        "failed": list_failed_documents(db, account_id, limit=5),
        "max_question": MAX_QUESTION,
        "space_left": _low_space(request.app.state.config.data_dir),
    }
    return templates.TemplateResponse(request, "overview.html", context)


def _low_space(folder: Path) -> str:
    """Return how much space is left if it is little, or nothing.

    With Docker Compose, the file storage and the databases are on the same disk as this folder.
    """
    disk = shutil.disk_usage(folder)
    if disk.free > max(LOW_SPACE_BYTES, disk.total * LOW_SPACE_SHARE):
        return ""
    return f"{disk.free / 1024**3:.1f} GB"
