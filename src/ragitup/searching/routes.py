from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response

from ragitup.accounts.routes import SignedIn, require_account
from ragitup.assistants.service import MAX_QUESTION
from ragitup.db import Connection
from ragitup.forms import FormError
from ragitup.knowledge.filter_form import FilterFields, FilterForm, filter_context
from ragitup.knowledge.routes import PROBLEMS, TEST_DEFAULTS, ToolsDep
from ragitup.knowledge.store import list_knowledge_bases
from ragitup.providers import service as providers
from ragitup.providers.store import get_default_models, model_label
from ragitup.retrieval.filters import check_filter
from ragitup.retrieval.search import search, search_settings
from ragitup.searching import service
from ragitup.web import Db, templates

router = APIRouter(prefix="/search", dependencies=[Depends(require_account)])

Text = Annotated[str, Form()]
Numbers = Annotated[list[int], Form()]


@router.get("")
def show_search(request: Request, db: Db) -> Response:
    form = TEST_DEFAULTS | {"rerank": "on"}
    return _page(request, db, form=form, chosen=None)


# POST, although nothing changes, because questions must not end up in the access log.
@router.post("")
def run_search(
    request: Request,
    db: Db,
    tools: ToolsDep,
    account: SignedIn,
    files: FilterFields,
    knowledge: Numbers = [],  # noqa: B006
    question: Text = "",
    again: Text = "",
    threshold: Text = "",
    keyword_weight: Text = "",
    candidates: Text = "",
    top_n: Text = "",
    rerank: Text = "",
    summary: Text = "",
    related: Text = "",
) -> Response:
    # A suggested search replaces the text in the field.
    question = (again or question).strip()
    context: dict[str, Any] = {
        "form": {
            "question": question,
            "threshold": threshold,
            "keyword_weight": keyword_weight,
            "candidates": candidates,
            "top_n": top_n,
            "rerank": rerank,
            "summary": summary,
            "related": related,
        },
        "chosen": knowledge,
        "files": files,
    }
    ranking_model = get_default_models(db).get("rerank") if rerank else None
    try:
        settings = search_settings(
            threshold, keyword_weight, candidates, top_n, ranking_model, files.read()
        )
        _check(question)
        visible = {base["id"] for base in list_knowledge_bases(db, account["id"])}
        bases = sorted(visible.intersection(knowledge))
        if not bases:
            raise FormError("Choose at least one knowledge base.")
        check_filter(db, bases, settings.files)
        models = providers.open_saved(db, tools.vault, tools.http)
        context["passages"] = search(db, tools.index, models, bases, question, settings).passages
    except PROBLEMS as error:
        context["error"] = str(error)
    return _page(request, db, **context)


@router.post("/summary")
def write_summary(
    request: Request,
    db: Db,
    tools: ToolsDep,
    account: SignedIn,
    question: Text = "",
    passage: Numbers = [],  # noqa: B006
) -> Response:
    """Return a piece of the page, which is loaded after the passages are shown."""
    context: dict[str, Any] = {}
    try:
        _check(question.strip())
        passages = service.list_passages(db, account["id"], passage[:50])
        if passages:
            models = providers.open_saved(db, tools.vault, tools.http)
            context["summary"] = service.summary(db, models, question.strip(), passages)
    except PROBLEMS as error:
        context["error"] = str(error)
    return templates.TemplateResponse(request, "search_summary.html", context)


@router.post("/related")
def suggest(request: Request, db: Db, tools: ToolsDep, question: Text = "") -> Response:
    context: dict[str, Any] = {}
    try:
        _check(question.strip())
        models = providers.open_saved(db, tools.vault, tools.http)
        context["related"] = service.related(db, models, question.strip())
    except PROBLEMS as error:
        context["error"] = str(error)
    return templates.TemplateResponse(request, "search_related.html", context)


def _check(question: str) -> None:
    if not 0 < len(question) <= MAX_QUESTION:
        raise FormError(f"Enter a question of 1 to {MAX_QUESTION:,} characters.")


def _page(
    request: Request, db: Connection, files: FilterForm | None = None, **context: Any
) -> Response:
    models = get_default_models(db)
    context |= filter_context(db, request.state.account["id"], files or FilterForm())
    context |= {
        "bases": list_knowledge_bases(db, request.state.account["id"]),
        "ranking_model": model_label(db, models.get("rerank")),
        "answer_model": model_label(db, models.get("llm")),
    }
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "search.html", context, status_code=status)
