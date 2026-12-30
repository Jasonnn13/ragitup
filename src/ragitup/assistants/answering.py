"""Answers a question from an assistant's knowledge. Every channel uses this."""

from collections.abc import Generator, Sequence
from dataclasses import dataclass, field

from ragitup.assistants import prompts
from ragitup.assistants.attachments import AttachedFile
from ragitup.db import Connection, Row
from ragitup.providers.client import ProviderError
from ragitup.providers.models import Models
from ragitup.providers.store import get_default_models
from ragitup.retrieval.index import Index
from ragitup.retrieval.search import Search, Settings, search
from ragitup.tracing.trace import Trace
from ragitup.websearch.tavily import MAX_QUESTION as MAX_WEB_QUESTION
from ragitup.websearch.tavily import Tavily, site

MODEL_OPTIONS = ("temperature", "top_p", "presence_penalty", "frequency_penalty")


@dataclass(frozen=True)
class Source:
    """A passage that the answer model is given."""

    document_name: str
    text: str
    # None if it is from an attached file or a web page.
    chunk_id: int | None = None
    # Only for a web page.
    url: str = ""

    @property
    def label(self) -> str:
        """Tell the model where the passage is from."""
        if self.url:
            return f"{self.document_name} (web page on {site(self.url)})"
        return self.document_name + ("" if self.chunk_id else prompts.ATTACHED)


@dataclass(frozen=True)
class Web:
    """The search of the web that someone chose for a question."""

    tavily: Tavily
    # Earlier questions of the conversation that were sent to the web too.
    earlier: Sequence[str]


@dataclass(frozen=True)
class Answer:
    text: str
    # What was looked for in the knowledge, in this order.
    searches: list[Search]
    unanswered: bool = False
    # The passages the answer refers to, by their number in the text.
    sources: dict[int, Source] = field(default_factory=dict)
    # What was sent to the web search.
    web_question: str = ""


def answer(
    db: Connection,
    index: Index,
    models: Models,
    trace: Trace,
    assistant: Row,
    knowledge_base_ids: list[int],
    history: list[prompts.Turn],
    question: str,
    files: Sequence[AttachedFile] = (),
    web: Web | None = None,
) -> Generator[str | Answer]:
    """Yield pieces of the answer as they are written, then the finished answer.

    Files are attached to this conversation. The model is given all of their text.
    """
    model = answer_model(db, assistant)
    search_question = question
    if history and assistant["multi_turn"]:
        request = prompts.rewrite_messages(history, question)
        search_question = "".join(models.chat(model, request, {"temperature": 0})).strip()

    settings = _search_settings(assistant, get_default_models(db).get("rerank"))
    search_question = search_question or question
    keywords = ""
    translations: list[str] = []
    languages = [name.strip() for name in assistant["languages"].split(",") if name.strip()]
    if assistant["find_keywords"] or languages:
        request = prompts.help_messages(search_question, assistant["find_keywords"], languages)
        reply = "".join(models.chat(model, request, {"temperature": 0}))
        keywords, translations = prompts.read_help(reply, languages)
    with trace.step("Search", "retriever", search_question) as step:
        found = search(
            db,
            index,
            models,
            knowledge_base_ids,
            search_question,
            settings,
            translations,
            keywords,
        )
        passages = [Source(item.document_name, item.text, item.chunk_id) for item in found.passages]
        step.output = [
            {"document": item.document_name, "score": round(item.score, 3), "text": item.text}
            for item in found.passages
        ]
    passages += [Source(file.name, text) for file in files for text in file.passages]
    web_question = ""
    if web is not None:
        web_question, pages = _search_web(web, models, model, trace, question)
        passages += pages
    nothing_found = Answer(
        assistant["empty_reply"], [found], unanswered=True, web_question=web_question
    )
    if not passages:
        yield nothing_found
        return

    messages = prompts.answer_messages(_system_prompt(assistant, passages), history, question)
    options = {name: assistant[name] for name in MODEL_OPTIONS if assistant[name] is not None}
    text = ""
    shown = 0
    for piece in models.chat(model, messages, options):
        text += piece
        # Hold back a possible NO_ANSWER, which must not appear on the page.
        if not prompts.NO_ANSWER.startswith(text.strip()[: len(prompts.NO_ANSWER)]):
            yield text[shown:]
            shown = len(text)
    if not text.strip():
        raise ProviderError("The model sent an empty answer. Try again or choose another model.")

    said_no = prompts.NO_ANSWER in text
    text = text.replace(prompts.NO_ANSWER, "").strip()
    if said_no and len(text) < 3:  # Some models add a full stop.
        yield nothing_found
        return
    text = prompts.keep_citations(text, len(passages) if assistant["show_citations"] else 0)
    sources = {number: passages[number - 1] for number in prompts.cited_numbers(text)}
    yield Answer(text, [found], sources=sources, web_question=web_question)


def _search_web(
    web: Web, models: Models, model: str, trace: Trace, question: str
) -> tuple[str, list[Source]]:
    """Return what was sent to the web search, and the pages found.

    Only what the person wrote for the web may be sent, so nothing else is used here.
    """
    if web.earlier:
        request = prompts.web_messages(web.earlier, question)
        question = "".join(models.chat(model, request, {"temperature": 0})).strip() or question
    question = question[:MAX_WEB_QUESTION]
    with trace.step("Web search", "retriever", question) as step:
        pages = web.tavily.search(question)
        step.output = [{"title": page.title, "url": page.url, "text": page.text} for page in pages]
    return question, [Source(page.title, page.text, url=page.url) for page in pages]


def answer_model(db: Connection, assistant: Row | None = None) -> str:
    model: str = (assistant and assistant["llm"]) or get_default_models(db).get("llm", "")
    if not model:
        raise ProviderError("Choose the default models first, on the Models page.")
    return model


def _system_prompt(assistant: Row, passages: list[Source]) -> str:
    knowledge = prompts.numbered([(item.label, item.text) for item in passages])
    values = parse_variables(assistant["variables"]) | {
        "name": assistant["name"],
        "purpose": assistant["purpose"] or "Answer questions about the passages.",
        "tone": assistant["tone"] or "Friendly and clear.",
        "knowledge": knowledge,
    }
    return prompts.system_prompt(
        assistant["system_prompt"],
        values,
        cite=bool(assistant["show_citations"]),
        web=any(item.url for item in passages),
    )


def _search_settings(assistant: Row, default_rerank_model: str | None) -> Settings:
    rerank_model = assistant["rerank_model"] or default_rerank_model
    return Settings(
        threshold=assistant["threshold"] / 100,
        keyword_weight=assistant["keyword_weight"] / 100,
        candidates=assistant["candidates"],
        top_n=assistant["top_n"],
        rerank_model=rerank_model if assistant["rerank"] else None,
    )


def parse_variables(text: str) -> dict[str, str]:
    """Read lines like "company = Acme"."""
    pairs = (line.partition("=") for line in text.splitlines() if line.strip())
    return {name.strip(): value.strip() for name, _, value in pairs}
