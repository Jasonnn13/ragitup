import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import ExitStack
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask
from starlette.datastructures import FormData, UploadFile

from ragitup.accounts.routes import SESSION_COOKIE, require_account
from ragitup.backup import service
from ragitup.backup.database import BackupError
from ragitup.db import Connection
from ragitup.files import FilesUnavailable
from ragitup.jobs.loop import Busy
from ragitup.knowledge.routes import ToolsDep
from ragitup.retrieval.index import IndexUnavailable
from ragitup.sources.store import restart_interrupted
from ragitup.web import Db, templates

# How many seconds the work in the background gets to finish its current step.
PATIENCE = 10

router = APIRouter(prefix="/backup", dependencies=[Depends(require_account)])


async def get_form(
    request: Request, signed_in: Annotated[None, Depends(require_account)]
) -> AsyncIterator[FormData]:
    """Read the form. FastAPI would store the file before checking who sent it."""
    async with request.form() as form:
        yield form


@router.get("")
def show_backup(request: Request) -> Response:
    return _page(request)


@router.post("/download")
def download(request: Request, db: Db, tools: ToolsDep) -> Response:
    # Not sent while it is written, so a problem can still be shown.
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as file:
        path = Path(file.name)
    try:
        service.save_backup(db, tools, path)
    except BaseException as error:
        path.unlink()
        if isinstance(error, (FilesUnavailable, IndexUnavailable)):
            return _page(request, error=f"{error} No backup was made.")
        raise
    remove = BackgroundTask(path.unlink)
    return FileResponse(path, filename=service.file_name(), background=remove)


@router.get("/copies/{name}")
def download_copy(request: Request, name: str) -> Response:
    for copy in service.list_copies(_folder(request)):
        if copy.name == name:
            return FileResponse(copy, filename=name)
    raise HTTPException(404)


@router.post("/restore")
def restore(
    request: Request, db: Db, tools: ToolsDep, form: Annotated[FormData, Depends(get_form)]
) -> Response:
    file = form.get("file")
    if not isinstance(file, UploadFile) or not file.filename:
        return _page(request, error="Choose a backup file.")
    if not form.get("confirm"):
        return _page(request, error="Confirm that everything will be replaced.")
    try:
        restored = _restore(request, db, tools, file)
    except (BackupError, FilesUnavailable) as error:
        return _page(request, error=str(error))
    except Busy:
        problem = "A file, a data source or a test is being processed. Try again when it is done."
        return _page(request, error=problem)
    notices = ["Everything is restored. Sign in with the account from the backup."]
    if restored.locked:
        notices.append(
            "The saved API keys and tokens were not restored, because the backup was made with"
            " another encryption key or was changed. Enter them again, or start the app with the"
            " RAGITUP_SECRET_KEY of that time and restore the backup again."
        )
    if restored.missing:
        notices.append(
            f"{restored.missing} passages were not in the search when the backup was made."
            " Process their files again."
        )
    response = templates.TemplateResponse(request, "login.html", {"notices": notices})
    response.delete_cookie(SESSION_COOKIE)
    return response


def _restore(
    request: Request, db: Connection, tools: ToolsDep, file: UploadFile
) -> service.Restored:
    state = request.app.state
    with ExitStack[None]() as paused:
        # Otherwise work that began with the old data could change the new data.
        for loop in (state.worker, state.syncer, state.tester, state.cleaner):
            paused.enter_context(loop.paused(PATIENCE))
        paused.enter_context(state.bots.disconnected())
        restored = service.restore(db, tools, file.file)
        restart_interrupted(db, int(time.time()))
    return restored


def _page(request: Request, **context: Any) -> Response:
    context["copies"] = [(copy.name, copy.stat()) for copy in service.list_copies(_folder(request))]
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "backup.html", context, status_code=status)


def _folder(request: Request) -> Path:
    folder: Path = request.app.state.config.data_dir / "backups"
    return folder
