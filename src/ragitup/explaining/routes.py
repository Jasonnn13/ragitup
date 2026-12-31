from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import Response

from ragitup.accounts.routes import require_account
from ragitup.assistants import store as assistants
from ragitup.assistants.routes import Assistant
from ragitup.db import Connection, Row
from ragitup.explaining import service, store
from ragitup.forms import FormError
from ragitup.testing import store as testing
from ragitup.testing.service import MAX_EXPECTED
from ragitup.web import Db, templates

router = APIRouter(prefix="/assistants/{assistant_id}", dependencies=[Depends(require_account)])


@dataclass(frozen=True)
class Subject:
    """An answer that someone asked in a conversation or that a test got."""

    question: str
    answer: str
    # Empty: the answer is older than this feature.
    searches: list[Row]
    tab: str
    back: tuple[str, str]
    # Only a test knows these in advance.
    expected: str = ""
    document_name: str = ""
    # The names of files that were attached to the question.
    files: Sequence[str] = ()
    # What was sent to the web search.
    web_question: str = ""
    # Whether attached files were too long to be used as a whole.
    files_in_part: bool = False


def get_message(db: Db, assistant: Assistant, message_id: int) -> Subject:
    message = assistants.find_message(db, assistant["id"], message_id)
    if message is None:
        raise HTTPException(404)
    return Subject(
        message["question"],
        message["answer"],
        store.list_message_searches(db, message_id),
        "Questions",
        (f"/assistants/{assistant['id']}?conversation={message['token']}", "The conversation"),
        files=message["files"],
        web_question=message["web_question"],
        files_in_part=message["files_in_part"],
    )


def get_result(db: Db, assistant: Assistant, result_id: int) -> Subject:
    result = testing.get_result(db, assistant["id"], result_id)
    if result is None:
        raise HTTPException(404)
    run = f"/assistants/{assistant['id']}/tests/runs/{result['run_id']}"
    return Subject(
        result["question"],
        result["answer"],
        store.list_result_searches(db, result_id),
        "Tests",
        (f"{run}#result-{result_id}", "All answers of this run"),
        result["expected"],
        result["document_name"],
    )


Message = Annotated[Subject, Depends(get_message)]
Result = Annotated[Subject, Depends(get_result)]
Expected = Annotated[str, Form()]
Passage = Annotated[int | None, Form()]


@router.get("/messages/{message_id}/why")
def show_message(request: Request, db: Db, assistant: Assistant, subject: Message) -> Response:
    return _page(request, db, assistant, subject)


@router.post("/messages/{message_id}/why")
def explain_message(
    request: Request,
    db: Db,
    assistant: Assistant,
    subject: Message,
    expected: Expected = "",
    passage: Passage = None,
) -> Response:
    return _page(request, db, assistant, subject, expected, passage)


@router.get("/tests/results/{result_id}/why")
def show_result(request: Request, db: Db, assistant: Assistant, subject: Result) -> Response:
    return _page(request, db, assistant, subject, subject.expected)


@router.post("/tests/results/{result_id}/why")
def explain_result(
    request: Request,
    db: Db,
    assistant: Assistant,
    subject: Result,
    expected: Expected = "",
    passage: Passage = None,
) -> Response:
    return _page(request, db, assistant, subject, expected, passage)


def _page(
    request: Request,
    db: Connection,
    assistant: Row,
    subject: Subject,
    expected: str | None = None,
    passage: int | None = None,
) -> Response:
    """Show the form, and the explanation if the expected answer is known."""
    context = {
        "assistant": assistant,
        "subject": subject,
        "expected": expected or "",
        "max_expected": MAX_EXPECTED,
        "steps": service.STEPS,
    }
    status = 200
    if subject.searches and expected is not None:
        try:
            context["explanation"] = service.explain(
                db,
                request.state.account,
                assistant,
                subject.searches,
                expected,
                subject.document_name,
                passage,
            )
        except FormError as error:
            context["error"] = str(error)
            status = 400
    return templates.TemplateResponse(request, "why.html", context, status_code=status)
