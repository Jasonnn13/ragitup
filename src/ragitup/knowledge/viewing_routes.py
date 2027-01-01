"""What the viewer beside the passages loads."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from ragitup.accounts.routes import require_account
from ragitup.files import FilesUnavailable
from ragitup.knowledge.parsing import UnreadableFile
from ragitup.knowledge.pictures import PicturesError
from ragitup.knowledge.routes import Document, ToolsDep
from ragitup.knowledge.viewing import read_parts, read_picture
from ragitup.web import templates

router = APIRouter(dependencies=[Depends(require_account)])


@router.get("/documents/{document_id}/view")
def show_text(request: Request, tools: ToolsDep, document: Document) -> Response:
    if document["kind"] in {"pdf", "picture"}:
        raise HTTPException(404)
    context: dict[str, Any] = {"document": document}
    try:
        with tools.files.open(document["id"]) as path:
            context["parts"], context["more"] = read_parts(path, document["kind"])
    except FileNotFoundError:
        context["problem"] = "The saved file is missing. Delete it here and add it again."
    except (UnreadableFile, FilesUnavailable) as error:
        context["problem"] = str(error)
    return templates.TemplateResponse(request, "document_view.html", context)


@router.get("/documents/{document_id}/picture")
def show_picture(tools: ToolsDep, document: Document) -> Response:
    if document["kind"] != "picture":
        raise HTTPException(404)
    try:
        with tools.files.open(document["id"]) as path:
            content, media_type = read_picture(path)
    except (FileNotFoundError, FilesUnavailable, PicturesError) as error:
        raise HTTPException(404) from error
    return Response(content, media_type=media_type)
