import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts.routes import SignedIn, require_account
from ragitup.db import Connection, Row
from ragitup.files import FilesUnavailable
from ragitup.forms import FormError
from ragitup.knowledge import service as knowledge
from ragitup.knowledge import store as documents
from ragitup.knowledge.routes import Base, ToolsDep
from ragitup.retrieval.index import IndexUnavailable
from ragitup.sharing import opened
from ragitup.sources import service, store
from ragitup.sources.kinds import KINDS, SourceForm
from ragitup.sources.origin import SourceError
from ragitup.web import Db, templates

SHOWN_RUNS = 10

router = APIRouter(dependencies=[Depends(require_account)])


def get_kind(kind: str) -> str:
    if kind not in KINDS:
        raise HTTPException(404)
    return kind


def get_source(db: Db, account: SignedIn, source_id: int) -> Row:
    return opened(store.get_source(db, source_id), account)


Kind = Annotated[str, Depends(get_kind)]
Source = Annotated[Row, Depends(get_source)]
Settings = Annotated[SourceForm, Form()]
Action = Annotated[str, Form()]


@router.get("/knowledge/{base_id}/sources")
def show_sources(request: Request, db: Db, base: Base) -> Response:
    context = {
        "base": base,
        "sources": store.list_sources(db, base["id"]),
        "kinds": KINDS,
        "intervals": service.INTERVALS,
    }
    return templates.TemplateResponse(request, "sources.html", context)


@router.get("/knowledge/{base_id}/sources/new/{kind}")
def show_new(request: Request, base: Base, kind: Kind) -> Response:
    return _new_page(request, base, kind, service.NEW)


@router.post("/knowledge/{base_id}/sources/new/{kind}")
def add_source(
    request: Request, db: Db, tools: ToolsDep, base: Base, kind: Kind, form: Settings
) -> Response:
    try:
        source_id = service.save_source(db, tools, base["id"], kind, form)
    except (FormError, SourceError) as error:
        return _new_page(request, base, kind, form, error=str(error))
    request.app.state.syncer.wake()
    return _go(f"/sources/{source_id}")


@router.get("/sources/{source_id}")
def show_source(request: Request, db: Db, source: Source, saved: bool = False) -> Response:
    return _source_page(request, db, source, service.form_of(source), saved=saved)


@router.post("/sources/{source_id}")
def change_source(
    request: Request,
    db: Db,
    tools: ToolsDep,
    source: Source,
    form: Settings,
    action: Action = "",
) -> Response:
    try:
        if action == "test":
            result = service.try_connection(tools, form, source)
            return _source_page(request, db, source, form, result=result)
        service.save_source(db, tools, source["knowledge_base_id"], source["kind"], form, source)
    except (FormError, SourceError) as error:
        return _source_page(request, db, source, form, error=str(error))
    request.app.state.syncer.wake()
    return _go(f"/sources/{source['id']}?saved=1")


@router.get("/sources/{source_id}/syncs")
def show_syncs(request: Request, db: Db, source: Source) -> Response:
    return templates.TemplateResponse(request, "sync_list.html", _syncs(db, source))


@router.post("/sources/{source_id}/sync")
def sync_now(request: Request, db: Db, source: Source) -> Response:
    store.request_sync(db, source["id"], int(time.time()))
    request.app.state.syncer.wake()
    return _go(f"/sources/{source['id']}")


@router.post("/sources/{source_id}/process")
def process_changed(request: Request, db: Db, source: Source) -> Response:
    pages = documents.list_pages(db, source["id"])
    knowledge.process_again(db, [page["id"] for page in pages if page["outdated"]])
    request.app.state.worker.wake()
    return _go(f"/knowledge/{source['knowledge_base_id']}")


@router.post("/sources/{source_id}/delete")
def delete_source(request: Request, db: Db, tools: ToolsDep, source: Source) -> Response:
    try:
        service.delete_source(db, tools, source)
    except (IndexUnavailable, FilesUnavailable) as error:
        form = service.form_of(source)
        return _source_page(request, db, source, form, error=f"{error} Nothing was deleted.")
    return _go(f"/knowledge/{source['knowledge_base_id']}/sources")


def _go(url: str) -> Response:
    return RedirectResponse(url, status_code=303)


def _syncs(db: Connection, source: Row) -> dict[str, Any]:
    runs = store.list_runs(db, source["id"], SHOWN_RUNS)
    due = source["next_sync_at"]
    pages = documents.list_pages(db, source["id"])
    return {
        "source": source,
        "runs": runs,
        "running": bool(runs) and runs[0]["status"] == "running",
        "waiting": due is not None and due <= time.time(),
        "pages": len(pages),
        "outdated": sum(page["outdated"] for page in pages),
    }


def _new_page(request: Request, base: Row, kind: str, form: SourceForm, **context: Any) -> Response:
    context |= {
        "base": base,
        "kind": kind,
        "about": KINDS[kind],
        "form": form,
        "intervals": service.INTERVALS,
        "section": "/knowledge",
    }
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "source_new.html", context, status_code=status)


def _source_page(
    request: Request, db: Connection, source: Row, form: SourceForm, **context: Any
) -> Response:
    context |= {
        **_syncs(db, source),
        "kind": source["kind"],
        "about": KINDS[source["kind"]],
        "form": form,
        "intervals": service.INTERVALS,
        "section": "/knowledge",
    }
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "source.html", context, status_code=status)
