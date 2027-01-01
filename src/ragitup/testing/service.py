from dataclasses import dataclass

from pydantic import BaseModel

from ragitup.assistants import store as assistants
from ragitup.assistants.answering import Answer, Web, answer, answer_model
from ragitup.assistants.prompts import keep_citations
from ragitup.assistants.service import MAX_QUESTION
from ragitup.db import Connection, Row
from ragitup.forms import FormError
from ragitup.knowledge.service import Tools
from ragitup.providers import service as providers
from ragitup.providers.client import ProviderError
from ragitup.providers.store import get_default_models
from ragitup.testing import store
from ragitup.testing.judge import judge_messages, read_verdict
from ragitup.testing.store import Verdict
from ragitup.tracing.trace import Trace
from ragitup.websearch.service import open_tavily

MAX_EXPECTED = 5000


class QuestionForm(BaseModel):
    question: str = ""
    expected: str = ""
    document_name: str = ""


@dataclass(frozen=True)
class Cost:
    """How many requests to models one run sends. For thorough answers, the most it can send."""

    answer: int
    search: int
    filter: int
    free_model: bool


def form_from_message(db: Connection, message: Row) -> QuestionForm:
    """Prepare a test from a question that was really asked. A bad answer is left out."""
    if message["unanswered"] or message["rating"] == -1:
        return QuestionForm(question=message["question"])
    # Only a file of the knowledge can be expected, not an attached file or a web page.
    names = [
        source["document_name"]
        for source in assistants.list_citations(db, message["id"])
        if not source["attached"] and not source["url"]
    ]
    return QuestionForm(
        question=message["question"],
        expected=keep_citations(message["answer"], 0),
        document_name=names[0] if names else "",
    )


def save_test(db: Connection, assistant_id: int, test_id: int | None, form: QuestionForm) -> None:
    question = form.question.strip()
    expected = form.expected.replace("\r\n", "\n").strip()
    document_name = form.document_name.strip()
    if not question or len(question) > MAX_QUESTION:
        raise FormError(f"Enter a question of 1 to {MAX_QUESTION:,} characters.")
    if not expected or len(expected) > MAX_EXPECTED:
        raise FormError(f"Enter an expected answer of 1 to {MAX_EXPECTED:,} characters.")
    if document_name and document_name not in store.list_files(db, assistant_id):
        raise FormError(f"The assistant's knowledge has no file with the name “{document_name}”.")
    if test_id is None:
        store.add_test(db, assistant_id, question, expected, document_name)
    else:
        store.change_test(db, test_id, question, expected, document_name)


def cost_of_run(db: Connection, assistant: Row, tests: int, thorough: bool) -> Cost:
    defaults = get_default_models(db)
    reranks = bool(assistant["rerank"] and (assistant["rerank_model"] or defaults.get("rerank")))
    helps = bool(assistant["find_keywords"] or assistant["languages"])
    searches = assistant["max_searches"] if thorough else 1
    return Cost(
        # One to answer, one to judge, and one between two searches to choose the next one.
        answer=(2 + helps * searches + searches - 1) * tests,
        search=(store.count_embedding_models(db, assistant["id"]) + reranks) * searches * tests,
        filter=searches * tests if thorough and assistant["filter_model"] else 0,
        free_model="free" in (assistant["llm"] or defaults.get("llm", "")),
    )


def model_of_run(db: Connection, tools: Tools, assistant: Row, chosen: str) -> str:
    """Return the model that a run uses: a chosen one, or that of the assistant."""
    if not chosen:
        return answer_model(db, assistant)
    providers.open_saved(db, tools.vault, tools.http).require("llm", chosen)
    return chosen


def pair_results(first: list[Row], second: list[Row]) -> list[tuple[Row, Row]]:
    """Return the results of the same tests in two runs, different verdicts first.

    A test that was changed or deleted since, or is new, cannot be compared.
    """
    others = {(item["test_id"], item["question"], item["expected"]): item for item in second}
    pairs = [
        (item, others[key])
        for item in sorted(first, key=lambda item: item["id"])
        if item["test_id"]
        and (key := (item["test_id"], item["question"], item["expected"])) in others
    ]
    return sorted(pairs, key=lambda pair: pair[0]["correct"] == pair[1]["correct"])


def check(db: Connection, tools: Tools, test: Row) -> Verdict:
    """Ask the assistant a test question and judge its answer. Nothing is saved."""
    assistant = assistants.get_assistant(db, test["assistant_id"])
    if assistant is None:
        raise ProviderError("The assistant was deleted.")
    models = providers.open_saved(db, tools.vault, tools.http)
    base_ids = assistants.assigned_knowledge(db, assistant["id"])
    web = Web(open_tavily(db, tools.vault, tools.http), []) if test["search_web"] else None
    pieces = answer(
        db,
        tools.index,
        models,
        Trace(),
        assistant | {"llm": test["llm"] or assistant["llm"]},
        base_ids,
        [],
        test["question"],
        web=web,
        thorough=test["thorough"],
    )
    given = next(piece for piece in pieces if isinstance(piece, Answer))

    text = keep_citations(given.text, 0)
    # Always the assistant's own model, so that all answers are judged in the same way.
    messages = judge_messages(test["question"], test["expected"], text)
    reply = "".join(models.chat(answer_model(db, assistant), messages, {"temperature": 0}))
    correct, reason = read_verdict(reply)
    wanted = test["document_name"]
    found = any(
        passage.document_name == wanted for item in given.searches for passage in item.passages
    )
    return Verdict(text, found if wanted else None, correct, reason, given.searches)
