from collections.abc import AsyncIterator
from dataclasses import asdict, replace
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from starlette.background import BackgroundTask
from starlette.datastructures import FormData, UploadFile

from ragitup.accounts.routes import SignedIn, require_account
from ragitup.db import Connection, Row
from ragitup.files import FilesUnavailable
from ragitup.forms import ChangedMeanwhile, FormError
from ragitup.knowledge import label_store, labels, listing, parsing, service, store
from ragitup.knowledge.enriching import writes_extras
from ragitup.knowledge.filter_form import FilterFields, FilterForm, filter_context
from ragitup.knowledge.listing import SORTS, STATUSES, Filter, label_choices, list_files
from ragitup.knowledge.service import Tools
from ragitup.knowledge.store import Extras
from ragitup.providers import service as providers
from ragitup.providers.client import ProviderError
from ragitup.providers.store import get_default_models, model_label
from ragitup.retrieval.filters import check_filter
from ragitup.retrieval.index import IndexUnavailable
from ragitup.retrieval.search import search, search_settings
from ragitup.sharing import opened, owned_by
from ragitup.web import MAX_UPLOAD_BYTES, Db, templates

PAGE_SIZE = 25
PROBLEMS = (FormError, ProviderError, IndexUnavailable)
TEST_DEFAULTS = {"threshold": "20", "keyword_weight": "30", "candidates": "64", "top_n": "8"}

router = APIRouter(dependencies=[Depends(require_account)])


def get_base(db: Db, account: SignedIn, base_id: int) -> Row:
    return opened(store.get_knowledge_base(db, base_id), account)


def get_document(db: Db, account: SignedIn, document_id: int) -> Row:
    return opened(store.get_document(db, document_id), account)


def get_chunk(db: Db, account: SignedIn, chunk_id: int) -> Row:
    return opened(store.get_chunk(db, chunk_id), account)


def get_tools(request: Request) -> Tools:
    tools: Tools = request.app.state.tools
    return tools


def get_filter(
    q: str = "", status: str = "", sort: str = "", base: str = "", label: str = ""
) -> Filter:
    """Read the choices above a list of files. An address may have been changed by hand."""
    return Filter(
        q=q.strip()[:255],
        status=status if status in STATUSES else "",
        sort=sort if sort in SORTS else "new",
        base=int(base) if base.isascii() and base.isdigit() and len(base) < 19 else 0,
        label=label if "=" in label else "",
    )


def get_page(page: int = 1) -> int:
    return min(max(page, 1), 1_000_000)


async def get_uploads(
    request: Request, signed_in: Annotated[None, Depends(require_account)]
) -> AsyncIterator[list[UploadFile]]:
    """Read uploaded files. FastAPI would store them before checking who sent them."""
    async with request.form() as form:
        yield [item for item in form.getlist("files") if isinstance(item, UploadFile)]


async def get_form(
    request: Request, signed_in: Annotated[None, Depends(require_account)]
) -> FormData:
    """Read a form whose fields depend on the labels of a knowledge base."""
    return await request.form()


Base = Annotated[Row, Depends(get_base)]
Document = Annotated[Row, Depends(get_document)]
Chunk = Annotated[Row, Depends(get_chunk)]
Wanted = Annotated[Filter, Depends(get_filter)]
PageNumber = Annotated[int, Depends(get_page)]
ToolsDep = Annotated[Tools, Depends(get_tools)]
Uploads = Annotated[list[UploadFile], Depends(get_uploads)]
Fields = Annotated[FormData, Depends(get_form)]
Text = Annotated[str, Form()]


@router.get("/knowledge")
def show_bases(request: Request, db: Db) -> Response:
    context = {
        "bases": store.list_knowledge_bases(db, request.state.account["id"]),
        "ready": "embedding" in get_default_models(db),
    }
    return templates.TemplateResponse(request, "knowledge.html", context)


@router.get("/knowledge/new")
def show_new_base(request: Request, db: Db) -> Response:
    if "embedding" not in get_default_models(db):
        return _go("/knowledge")
    return _new_base_page(request, {"name": "", "parser": "general", "sharing": "private"})


@router.post("/knowledge")
def create_base(
    request: Request,
    db: Db,
    account: SignedIn,
    name: Text = "",
    parser: Text = "general",
    sharing: Text = "",
) -> Response:
    try:
        base_id = service.create_knowledge_base(db, account, name, parser, sharing)
    except FormError as error:
        form = {"name": name, "parser": parser, "sharing": sharing}
        return _new_base_page(request, form, str(error))
    return _go(f"/knowledge/{base_id}")


@router.get("/knowledge/{base_id}")
def show_files(request: Request, db: Db, base: Base, wanted: Wanted, page: PageNumber) -> Response:
    return _files_page(request, db, base, wanted, page)


@router.get("/knowledge/{base_id}/files")
def show_file_list(
    request: Request, db: Db, base: Base, wanted: Wanted, page: PageNumber
) -> Response:
    context = _file_list(request, db, wanted, page, base)
    return templates.TemplateResponse(request, "file_list.html", context)


@router.get("/files")
def show_all_files(request: Request, db: Db, wanted: Wanted, page: PageNumber) -> Response:
    context = {
        **_file_list(request, db, wanted, page),
        "bases": store.list_knowledge_bases(db, request.state.account["id"]),
        "choices": label_choices(db, request.state.account["id"]),
        "section": "/knowledge",
    }
    return templates.TemplateResponse(request, "all_files.html", context)


@router.get("/files/list")
def show_all_files_list(request: Request, db: Db, wanted: Wanted, page: PageNumber) -> Response:
    context = _file_list(request, db, wanted, page)
    return templates.TemplateResponse(request, "file_list.html", context)


@router.post("/knowledge/{base_id}/files")
def add_files(request: Request, db: Db, tools: ToolsDep, base: Base, files: Uploads) -> Response:
    problems = []
    for file in files:
        try:
            service.add_file(db, tools, base["id"], file.filename or "", file.file)
        except FormError as error:
            problems.append(str(error))
        except FilesUnavailable as error:
            problems.append(f"{file.filename}: not added. {error}")
    request.app.state.worker.wake()
    if problems or not files:
        return _files_page(request, db, base, problems=problems or ["Choose at least one file."])
    return _go(f"/knowledge/{base['id']}")


@router.post("/knowledge/{base_id}/chosen")
def change_chosen_files(
    request: Request,
    db: Db,
    tools: ToolsDep,
    base: Base,
    wanted: Wanted,
    page: PageNumber,
    form: Fields,
) -> Response:
    """Do the same with several files, then show the same part of the list again."""
    given = [str(item) for item in form.getlist("file")]
    ids = [int(item) for item in given if item.isascii() and item.isdigit() and len(item) < 19]
    chosen, action = store.among(db, base["id"], ids), form.get("action")
    try:
        if not chosen:
            raise FormError("Choose at least one file.")
        if action in {"enable", "disable"}:
            store.set_documents_enabled(db, chosen, action == "enable")
        elif action == "process":
            service.process_again(db, chosen)
            request.app.state.worker.wake()
        elif action == "label":
            values = labels.read_values(label_store.list_labels(db, base["id"]), form)
            # What is left empty stays as it is.
            values = {label_id: value for label_id, value in values.items() if value}
            if not values:
                raise FormError("Fill in at least one label.")
            label_store.set_values(db, chosen, values)
        elif action == "delete":
            service.delete_documents(db, tools, base["embedding_model"], chosen)
        else:
            raise HTTPException(400)
    except FormError as error:
        return _files_page(request, db, base, wanted, page, [str(error)])
    except (IndexUnavailable, FilesUnavailable) as error:
        return _files_page(request, db, base, wanted, page, [f"{error} Nothing was deleted."])
    query = f"&{wanted.query}" if wanted.query else ""
    return _go(f"/knowledge/{base['id']}?page={page}{query}")


@router.post("/knowledge/{base_id}/process")
def process_all_files(request: Request, db: Db, base: Base) -> Response:
    service.process_again(db, store.list_document_ids(db, base["id"]))
    request.app.state.worker.wake()
    return _go(f"/knowledge/{base['id']}")


@router.get("/knowledge/{base_id}/settings")
def show_settings(request: Request, db: Db, base: Base, saved: bool = False) -> Response:
    return _settings_page(request, db, base, form=_form_of(base), saved=saved)


@router.post("/knowledge/{base_id}/settings")
def save_settings(
    request: Request,
    db: Db,
    account: SignedIn,
    base: Base,
    version: Text = "",
    name: Text = "",
    sharing: Text = "",
    avatar: Text = "",
    description: Text = "",
    language: Text = "",
    parser: Text = "",
    chunk_size: Text = "",
    overlap: Text = "",
    delimiters: Text = "",
    pdf_reader: Text = "",
    read_scans: Text = "",
    heading_level: Text = "",
    combine_sections: Text = "",
    skip_page_edges: Text = "",
    skip_contents: Text = "",
    tables_apart: Text = "",
    table_context: Text = "",
    part_size: Text = "",
    name_weight: Text = "",
    priority: Text = "",
    write_keywords: Text = "",
    write_questions: Text = "",
    write_summary: Text = "",
    picture_limit: Text = "",
    picture_prompt: Text = "",
) -> Response:
    form = {
        "version": version,
        "name": name,
        "sharing": sharing,
        "avatar": avatar,
        "description": description,
        "language": language,
        "parser": parser,
        "chunk_size": chunk_size,
        "overlap": overlap,
        "delimiters": delimiters,
        "pdf_reader": pdf_reader,
        "read_scans": read_scans,
        "heading_level": heading_level,
        "combine_sections": combine_sections,
        "skip_page_edges": skip_page_edges,
        "skip_contents": skip_contents,
        "tables_apart": tables_apart,
        "table_context": table_context,
        "part_size": part_size,
        "name_weight": name_weight,
        "priority": priority,
        "write_keywords": write_keywords,
        "write_questions": write_questions,
        "write_summary": write_summary,
        "picture_limit": picture_limit,
        "picture_prompt": picture_prompt,
    }
    try:
        service.save_settings(db, account, base, **form)
    except FormError as error:
        if isinstance(error, ChangedMeanwhile):
            form["version"] = base["version"]  # Saving again replaces them knowingly.
        return _settings_page(request, db, base, form=form, error=str(error))
    return _go(f"/knowledge/{base['id']}/settings?saved=1")


@router.post("/knowledge/{base_id}/model")
def change_model(
    request: Request, db: Db, tools: ToolsDep, base: Base, model: Text = ""
) -> Response:
    try:
        service.change_model(db, tools, base, model)
    except PROBLEMS as error:
        return _settings_page(request, db, base, form=_form_of(base), error=str(error))
    request.app.state.worker.wake()
    return _go(f"/knowledge/{base['id']}")


@router.post("/knowledge/{base_id}/delete")
def delete_base(
    request: Request, db: Db, tools: ToolsDep, account: SignedIn, base: Base
) -> Response:
    owned_by(base, account)
    try:
        service.delete_knowledge_base(db, tools, base)
    except (IndexUnavailable, FilesUnavailable) as error:
        problem = f"{error} Nothing was deleted."
        return _settings_page(request, db, base, form=_form_of(base), error=problem)
    return _go("/knowledge")


@router.get("/knowledge/{base_id}/test")
def show_test(request: Request, db: Db, account: SignedIn, base: Base) -> Response:
    ranking_model = get_default_models(db).get("rerank")
    form = TEST_DEFAULTS | {"rerank": "on" if ranking_model else ""}
    label = model_label(db, ranking_model)
    context = {"base": base, "ranking_model": label, "form": form}
    context |= filter_context(db, account["id"], FilterForm(), base["id"])
    return templates.TemplateResponse(request, "search_test.html", context)


# POST, although nothing changes, because questions must not end up in the access log.
@router.post("/knowledge/{base_id}/test")
def run_test(
    request: Request,
    db: Db,
    tools: ToolsDep,
    account: SignedIn,
    base: Base,
    files: FilterFields,
    question: Text = "",
    threshold: Text = "",
    keyword_weight: Text = "",
    candidates: Text = "",
    top_n: Text = "",
    rerank: Text = "",
) -> Response:
    ranking_model = get_default_models(db).get("rerank")
    context: dict[str, Any] = filter_context(db, account["id"], files, base["id"])
    context |= {
        "base": base,
        "ranking_model": model_label(db, ranking_model),
        "form": {
            "question": question,
            "threshold": threshold,
            "keyword_weight": keyword_weight,
            "candidates": candidates,
            "top_n": top_n,
            "rerank": rerank,
        },
    }
    try:
        settings = search_settings(
            threshold,
            keyword_weight,
            candidates,
            top_n,
            ranking_model if rerank else None,
            files.read(),
        )
        check_filter(db, [base["id"]], settings.files)
        if not question.strip():
            raise FormError("Enter a question.")
        models = providers.open_saved(db, tools.vault, tools.http)
        context["passages"] = search(
            db, tools.index, models, [base["id"]], question.strip(), settings
        ).passages
    except PROBLEMS as error:
        context["error"] = str(error)
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "search_test.html", context, status_code=status)


@router.get("/documents/{document_id}")
def show_document(
    request: Request, db: Db, document: Document, q: str = "", page: int = 1
) -> Response:
    return _document_page(request, db, document, q=q, page=page)


@router.post("/documents/{document_id}/process")
def process_document_again(request: Request, db: Db, document: Document) -> Response:
    service.process_again(db, [document["id"]])
    request.app.state.worker.wake()
    return _go(f"/knowledge/{document['knowledge_base_id']}")


@router.post("/documents/{document_id}/pages")
def choose_pages(request: Request, db: Db, document: Document, pages: Text = "") -> Response:
    try:
        service.choose_pages(db, document, pages)
    except FormError as error:
        document["pages"] = pages
        return _document_page(request, db, document, error=str(error))
    request.app.state.worker.wake()
    return _go(f"/knowledge/{document['knowledge_base_id']}")


@router.post("/documents/{document_id}/name")
def rename_document(request: Request, db: Db, document: Document, name: Text = "") -> Response:
    try:
        service.rename_document(db, document, name)
    except FormError as error:
        return _document_page(request, db, document, error=str(error), new_name=name)
    return _go(f"/documents/{document['id']}")


@router.post("/documents/{document_id}/labels")
def save_labels(request: Request, db: Db, document: Document, form: Fields) -> Response:
    try:
        known = label_store.list_labels(db, document["knowledge_base_id"])
        labels.change_values(db, document["id"], labels.read_values(known, form))
    except FormError as error:
        return _document_page(request, db, document, error=str(error), entered=form)
    return _go(f"/documents/{document['id']}")


@router.post("/documents/{document_id}/state")
def switch_document(db: Db, document: Document, action: Text = "") -> Response:
    if action not in {"enable", "disable"}:
        raise HTTPException(400)
    store.set_documents_enabled(db, [document["id"]], action == "enable")
    return _go(f"/documents/{document['id']}")


@router.get("/documents/{document_id}/download")
def download_document(request: Request, db: Db, tools: ToolsDep, document: Document) -> Response:
    copy = tools.files.open(document["id"])
    try:
        path = copy.__enter__()
    except FileNotFoundError:
        problem = "The saved file is missing. Delete it here and add it again."
        return _document_page(request, db, document, error=problem)
    except FilesUnavailable as error:
        return _document_page(request, db, document, error=str(error))
    # Never shown in the browser, because a web page in it could act for the person signed in.
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=service.download_name(document),
        background=BackgroundTask(copy.__exit__, None, None, None),
    )


@router.post("/documents/{document_id}/delete")
def delete_document(request: Request, db: Db, tools: ToolsDep, document: Document) -> Response:
    try:
        service.delete_documents(db, tools, document["embedding_model"], [document["id"]])
    except (IndexUnavailable, FilesUnavailable) as error:
        return _document_page(request, db, document, error=f"{error} Nothing was deleted.")
    return _go(f"/knowledge/{document['knowledge_base_id']}")


@router.post("/documents/{document_id}/passages")
def add_chunk(
    request: Request, db: Db, tools: ToolsDep, document: Document, text: Text = ""
) -> Response:
    try:
        service.add_chunk(db, tools, document, text)
    except PROBLEMS as error:
        return _document_page(request, db, document, error=str(error), new_text=text)
    return _go(f"/documents/{document['id']}?page={_last_page(db, document['id'])}")


@router.get("/passages/{chunk_id}")
def show_chunk(db: Db, chunk: Chunk) -> Response:
    """Open the page of the document that shows this passage."""
    page = store.count_chunks_before(db, chunk) // PAGE_SIZE + 1
    return _go(f"/documents/{chunk['document_id']}?page={page}#passage-{chunk['id']}")


@router.post("/passages/{chunk_id}")
def change_chunk(
    request: Request,
    db: Db,
    tools: ToolsDep,
    account: SignedIn,
    chunk: Chunk,
    form: Fields,
    action: Text = "",
    text: Text = "",
    keywords: Text = "",
    questions: Text = "",
    summary: Text = "",
    q: Text = "",
    page: Annotated[int, Form()] = 1,
) -> Response:
    edited = {}
    try:
        if action == "save":
            extras = Extras(keywords, questions, summary)
            given = {
                name.removeprefix("label-"): value
                for name, value in form.items()
                if name.startswith("label-")
            }
            edited = {chunk["id"]: {"text": text, **asdict(extras), "labels": given}}
            known = label_store.list_labels(db, chunk["knowledge_base_id"])
            service.edit_chunk(db, tools, chunk, text, extras, labels.read_values(known, form))
        elif action in {"enable", "disable"}:
            service.set_chunk_enabled(db, tools, chunk, action == "enable")
        elif action == "delete":
            service.delete_chunk(db, tools, chunk)
        else:
            raise HTTPException(400)
    except PROBLEMS as error:
        document = get_document(db, account, chunk["document_id"])
        return _document_page(
            request, db, document, q=q, page=page, error=str(error), edited=edited
        )
    query = urlencode({"q": q, "page": page})
    return _go(f"/documents/{chunk['document_id']}?{query}#passage-{chunk['id']}")


def _go(url: str) -> Response:
    return RedirectResponse(url, status_code=303)


def _last_page(db: Connection, document_id: int) -> int:
    _, total = store.list_chunks(db, document_id, "", 0, 0)
    return max(1, -(-total // PAGE_SIZE))


def _new_base_page(request: Request, form: dict[str, str], error: str = "") -> Response:
    context = {
        "form": form,
        "error": error,
        "parsers": service.PARSERS,
        "section": "/knowledge",
    }
    status = 400 if error else 200
    return templates.TemplateResponse(request, "knowledge_new.html", context, status_code=status)


def _file_list(
    request: Request, db: Connection, wanted: Filter, page: int, base: Row | None = None
) -> dict[str, Any]:
    """Return what the list of files shows, for one knowledge base or for all of them."""
    if base:
        wanted = replace(wanted, base=base["id"])
    documents, total = list_files(db, request.state.account["id"], wanted, page)
    return {
        "base": base,
        "documents": documents,
        "total": total,
        # The address of one knowledge base already names it.
        "wanted": replace(wanted, base=0) if base else wanted,
        "statuses": STATUSES,
        "sorts": SORTS,
        "page": page,
        "pages": max(1, -(-total // listing.FILES_PER_PAGE)),
    }


def _files_page(
    request: Request,
    db: Connection,
    base: Row,
    wanted: Filter = Filter(),  # noqa: B008
    page: int = 1,
    problems: list[str] | None = None,
) -> Response:
    context = {
        **_file_list(request, db, wanted, page, base),
        "problems": problems or [],
        "choices": label_choices(db, request.state.account["id"], base["id"]),
        "labels": label_store.list_labels(db, base["id"]),
        "assistants": store.list_users(db, base, request.state.account["id"]),
        "parsers": service.PARSERS,
        "embedding_label": model_label(db, base["embedding_model"]),
        "writes": writes_extras(base),
        "accept": ",".join(parsing.KINDS),
        "max_megabytes": service.MAX_FILE_BYTES // 1024**2,
        "max_upload_megabytes": MAX_UPLOAD_BYTES // 1024**2,
    }
    status = 400 if problems else 200
    return templates.TemplateResponse(request, "files.html", context, status_code=status)


def _form_of(base: Row) -> dict[str, Any]:
    return {**base, "sharing": "public" if base["is_public"] else "private"}


def _settings_page(request: Request, db: Connection, base: Row, **context: Any) -> Response:
    users = store.list_users(db, base, request.state.account["id"])
    embedding_label = model_label(db, base["embedding_model"])
    context |= {
        "base": base,
        "parsers": service.PARSERS,
        "pdf_readers": service.PDF_READERS,
        "writes": writes_extras(base),
        "chunks": store.count_chunks(db, base["id"]),
        "free_model": "free" in get_default_models(db).get("llm", ""),
        "embedding_label": embedding_label,
        "picture_model": model_label(db, get_default_models(db).get("picture")),
        "need_public": [user for user in users if user["needs_public"]],
    }
    if store.can_change_model(db, base["id"]):
        state = request.app.state
        try:
            models, context["models_problems"] = providers.open_saved(
                db, state.vault, state.http
            ).offered()
            context["models"] = models["embedding"]
        except ProviderError as error:
            context["models_problems"] = [str(error)]
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "base_settings.html", context, status_code=status)


def _document_page(
    request: Request,
    db: Connection,
    document: Row,
    q: str = "",
    page: int = 1,
    **context: Any,
) -> Response:
    page = min(max(page, 1), 1_000_000)
    chunks, total = store.list_chunks(
        db, document["id"], q.strip(), PAGE_SIZE, (page - 1) * PAGE_SIZE
    )
    known = label_store.list_labels(db, document["knowledge_base_id"])
    context |= {
        "document": document,
        "writes": writes_extras(document),
        # A passage has the labels of its row by their ID as text.
        "labels": [{**label, "key": str(label["id"])} for label in known],
        "values": label_store.list_values(db, document["id"]),
        "chunks": chunks,
        "total": total,
        "q": q.strip(),
        "page": page,
        "pages": max(1, -(-total // PAGE_SIZE)),
        "section": "/knowledge",
    }
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "document.html", context, status_code=status)
