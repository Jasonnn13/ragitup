from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ragitup.accounts.routes import require_account
from ragitup.assistants import store as assistants
from ragitup.assistants.routes import Assistant
from ragitup.assistants.service import MAX_QUESTION
from ragitup.db import Connection, Row
from ragitup.forms import FormError
from ragitup.knowledge.routes import ToolsDep
from ragitup.providers import service as providers
from ragitup.providers.client import ProviderError
from ragitup.providers.store import get_default_models, model_label
from ragitup.testing import service, store
from ragitup.testing.service import QuestionForm
from ragitup.web import Db, templates


def _day(seconds: int) -> str:
    moment = datetime.fromtimestamp(seconds, UTC)
    return f"{moment.day} {moment:%b}"


templates.env.filters["day"] = _day
templates.env.filters["time"] = lambda seconds: f"{datetime.fromtimestamp(seconds, UTC):%H:%M}"

# "1:acme/small" is shown as "small" where there is little room.
templates.env.filters["short_model"] = lambda model: model.partition(":")[2].rpartition("/")[2]

router = APIRouter(
    prefix="/assistants/{assistant_id}/tests", dependencies=[Depends(require_account)]
)


def get_test(db: Db, assistant: Assistant, test_id: int) -> Row:
    test = store.get_test(db, assistant["id"], test_id)
    if test is None:
        raise HTTPException(404)
    return test


Test = Annotated[Row, Depends(get_test)]
Fields = Annotated[QuestionForm, Form()]


@router.get("")
def show_tests(request: Request, db: Db, assistant: Assistant) -> Response:
    return templates.TemplateResponse(request, "tests.html", _overview(db, assistant))


@router.get("/new")
def show_new(
    request: Request, db: Db, assistant: Assistant, message: int | None = None
) -> Response:
    form = QuestionForm()
    if message is not None:
        asked = assistants.find_message(db, assistant["id"], message)
        if asked is None:
            raise HTTPException(404)
        form = service.form_from_message(db, asked)
    return _form_page(request, db, assistant, form)


@router.post("/new")
def add(request: Request, db: Db, assistant: Assistant, form: Fields) -> Response:
    return _save(request, db, assistant, None, form)


@router.get("/runs")
def show_runs(request: Request, db: Db, assistant: Assistant) -> Response:
    return templates.TemplateResponse(request, "test_runs.html", _overview(db, assistant))


@router.post("/runs")
def start(
    request: Request,
    db: Db,
    tools: ToolsDep,
    assistant: Assistant,
    thorough: Annotated[bool, Form()] = False,
    web: Annotated[bool, Form()] = False,
    llm: Annotated[str, Form()] = "",
) -> Response:
    if (thorough and not assistant["allow_thorough"]) or (web and not assistant["searches_web"]):
        raise HTTPException(400)
    try:
        model = service.model_of_run(db, tools, assistant, llm)
    except ProviderError as error:
        context = _overview(db, assistant) | {"error": str(error)}
        return templates.TemplateResponse(request, "tests.html", context, status_code=400)
    store.start_run(db, assistant["id"], model, thorough, web)
    request.app.state.tester.wake()
    return _go(assistant)


@router.get("/models")
def show_models(request: Request, db: Db, tools: ToolsDep, assistant: Assistant) -> Response:
    """Return the field for the model, which is loaded later because it asks all providers."""
    context: dict[str, Any] = {"used": _used_label(db, assistant), "models": []}
    try:
        models, context["problems"] = providers.open_saved(db, tools.vault, tools.http).offered()
        context["models"] = models["llm"]
    except ProviderError as error:
        context["problems"] = [str(error)]
    return templates.TemplateResponse(request, "test_models.html", context)


@router.get("/runs/{run_id}")
def show_run(request: Request, db: Db, assistant: Assistant, run_id: int) -> Response:
    runs = store.list_runs(db, assistant["id"])
    context = {
        "assistant": assistant,
        "run": _run(runs, run_id),
        "others": [run for run in runs if run["id"] != run_id],
        "model_names": _model_labels(db, runs),
        "results": store.list_results(db, run_id),
    }
    return templates.TemplateResponse(request, "test_run.html", context)


@router.get("/runs/{run_id}/compare")
def compare_runs(
    request: Request, db: Db, assistant: Assistant, run_id: int, other: int
) -> Response:
    runs = store.list_runs(db, assistant["id"])
    chosen = [_run(runs, run_id), _run(runs, other)]
    pairs = service.pair_results(store.list_results(db, run_id), store.list_results(db, other))
    context = {
        "assistant": assistant,
        "runs": chosen,
        "model_names": _model_labels(db, chosen),
        "pairs": pairs,
    }
    return templates.TemplateResponse(request, "test_compare.html", context)


@router.post("/runs/{run_id}/stop")
def stop(db: Db, assistant: Assistant, run_id: int) -> Response:
    run = _run(store.list_runs(db, assistant["id"]), run_id)
    store.end_run(db, run["id"], "stopped")
    return _go(assistant)


@router.get("/{test_id}")
def show_test(request: Request, db: Db, assistant: Assistant, test: Test) -> Response:
    return _form_page(request, db, assistant, QuestionForm.model_validate(dict(test)), test=test)


@router.post("/{test_id}")
def change(request: Request, db: Db, assistant: Assistant, test: Test, form: Fields) -> Response:
    return _save(request, db, assistant, test, form)


@router.post("/{test_id}/delete")
def delete(db: Db, assistant: Assistant, test: Test) -> Response:
    store.delete_test(db, test["id"])
    return _go(assistant)


def _run(runs: list[Row], run_id: int) -> Row:
    for run in runs:
        if run["id"] == run_id:
            return run
    raise HTTPException(404)


def _model_labels(db: Connection, runs: list[Row]) -> dict[str, str]:
    """Return the names of the models that were used, by how they are saved."""
    return {model: model_label(db, model) for model in {run["llm"] for run in runs}}


def _used_label(db: Connection, assistant: Row) -> str:
    return model_label(db, assistant["llm"] or get_default_models(db).get("llm"))


def _overview(db: Connection, assistant: Row) -> dict[str, Any]:
    runs = store.list_runs(db, assistant["id"])
    running = next((run for run in runs if run["status"] == "running"), None)
    tests = store.list_tests(db, assistant["id"])
    verdicts = store.list_verdicts(db, assistant["id"])
    return {
        "assistant": assistant,
        "tests": tests,
        "cost": service.cost_of_run(db, assistant, len(tests), thorough=False),
        "thorough_cost": service.cost_of_run(db, assistant, len(tests), thorough=True),
        "runs": runs,
        "model_names": _model_labels(db, runs),
        "used": _used_label(db, assistant),
        "running": running,
        "cells": {(verdict["run_id"], verdict["test_id"]): verdict for verdict in verdicts},
    }


def _save(
    request: Request,
    db: Connection,
    assistant: Row,
    test: Row | None,
    form: QuestionForm,
) -> Response:
    try:
        service.save_test(db, assistant["id"], test["id"] if test else None, form)
    except FormError as error:
        return _form_page(request, db, assistant, form, test=test, error=str(error))
    return _go(assistant)


def _form_page(
    request: Request,
    db: Connection,
    assistant: Row,
    form: QuestionForm,
    **context: Any,
) -> Response:
    context |= {
        "assistant": assistant,
        "form": form,
        "files": store.list_files(db, assistant["id"]),
        "max_question": MAX_QUESTION,
        "max_expected": service.MAX_EXPECTED,
    }
    status = 400 if "error" in context else 200
    return templates.TemplateResponse(request, "test_form.html", context, status_code=status)


def _go(assistant: Row) -> Response:
    return RedirectResponse(f"/assistants/{assistant['id']}/tests", status_code=303)
