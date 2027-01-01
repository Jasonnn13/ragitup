"""Answers a question from an assistant's knowledge. Every channel uses this."""

from collections.abc import Generator, Sequence
from dataclasses import dataclass, field

from ragitup.assistants import excerpts, prompts
from ragitup.assistants.attachments import AttachedFile
from ragitup.assistants.thorough import Searching, search_thoroughly
from ragitup.db import Connection, Row
from ragitup.providers.client import ProviderError, Tokens
from ragitup.providers.models import Models
from ragitup.providers.store import get_default_models
from ragitup.retrieval.filters import read_filter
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
    # Whether it is from an attached file of which the model is given only some passages.
    excerpt: bool = False

    @property
    def label(self) -> str:
        """Tell the model where the passage is from."""
        if self.url:
            return f"{self.document_name} (web page on {site(self.url)})"
        if self.chunk_id:
            return self.document_name
        return self.document_name + (prompts.EXCERPT if self.excerpt else prompts.ATTACHED)


@dataclass(frozen=True)
class Web:
    """The search of the web that someone chose for a question."""

    tavily: Tavily
    # Earlier questions of the conversation that were sent to the web too.
    earlier: Sequence[str]


@dataclass(frozen=True)
class Found:
    """What a question is answered from."""

    # What was looked for in the knowledge, in this order.
    searches: list[Search]
    passages: list[Source]
    # What was sent to the web search.
    web_question: str
    # Whether the attached files were too long to be used as a whole.
    files_in_part: bool = False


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
    # Whether the attached files were too long to be used as a whole.
    files_in_part: bool = False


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
    thorough: bool = False,
    described: Sequence[str] = (),
) -> Generator[str | Searching | Answer]:
    """Yield pieces of the answer as they are written, then the finished answer.

    Files are attached to this conversation. The model is given all of their text, or the
    passages that fit the question if they are long. Long files need vectors.
    A thorough answer searches the knowledge several times, and first yields each search.
    Described is the text about the pictures that came with this question.
    """
    found = yield from find_passages(
        db,
        index,
        models,
        trace,
        assistant,
        knowledge_base_ids,
        history,
        question,
        files,
        web,
        thorough,
        described,
    )
    model = answer_model(db, assistant)
    yield from write_answer(models, model, assistant, found, history, question, thorough)


def find_passages(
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
    thorough: bool = False,
    described: Sequence[str] = (),
) -> Generator[Searching, None, Found]:
    """Collect what the answer model is given. See `answer`."""
    model = answer_model(db, assistant)
    search_question = question
    earlier = history if assistant["multi_turn"] else []
    if earlier or described:
        request = prompts.rewrite_messages(earlier, question, described)
        search_question = "".join(models.chat(model, request, {"temperature": 0})).strip()

    search_question = search_question or question

    def find(wanted: str) -> Search:
        return _search_knowledge(
            db, index, models, trace, assistant, knowledge_base_ids, model, wanted
        )

    long = excerpts.are_long(files)
    if long:
        weight = assistant["keyword_weight"] / 100
        chosen = excerpts.choose_passages(models, files, search_question, weight)
        others = [Source(name, text, excerpt=True) for name, text in chosen]
    else:
        others = [Source(file.name, text) for file in files for text in file.passages]
    web_question = ""
    if web is not None:
        # Before the model reads any passage, so that none can change what is sent to the web.
        web_question, pages = _search_web(web, models, model, trace, question)
        others += pages
    if thorough:
        known = [(item.label, item.text) for item in others]
        searches = yield from search_thoroughly(
            find, models, model, assistant, search_question, known
        )
    else:
        searches = [find(search_question)]
    # Several searches can find the same passage.
    found = {item.chunk_id: item for one in searches for item in one.passages}
    passages = [Source(item.document_name, item.text, item.chunk_id) for item in found.values()]
    return Found(searches, passages + others, web_question, long)


def write_answer(
    models: Models,
    model: str,
    assistant: Row,
    found: Found,
    history: list[prompts.Turn],
    question: str,
    thorough: bool = False,
    tokens: Tokens | None = None,
) -> Generator[str | Answer]:
    """Yield pieces of the answer as this model writes them, then the finished answer."""
    passages = found.passages
    nothing_found = Answer(
        assistant["empty_reply"],
        found.searches,
        unanswered=True,
        web_question=found.web_question,
        files_in_part=found.files_in_part,
    )
    if not passages:
        yield nothing_found
        return

    messages = prompts.answer_messages(
        _system_prompt(assistant, passages, thorough), history, question
    )
    options = {name: assistant[name] for name in MODEL_OPTIONS if assistant[name] is not None}
    numbering = prompts.Numbering(len(passages) if assistant["show_citations"] else 0)
    text = ""
    waiting = ""
    started = False
    for piece in models.chat(model, messages, options, tokens):
        text += piece
        waiting += piece
        # Hold back a possible NO_ANSWER, which must not appear on the page.
        if not prompts.NO_ANSWER.startswith(text.strip()[: len(prompts.NO_ANSWER)]):
            # Someone may keep these pieces, so they need the numbers of the finished answer.
            if ready := numbering.add(waiting):
                yield ready
                started = True
            waiting = ""
    if not text.strip():
        raise ProviderError("The model sent an empty answer. Try again or choose another model.")

    said_no = prompts.NO_ANSWER in text
    text = text.replace(prompts.NO_ANSWER, "").strip()
    if said_no and len(text) < 3:  # Some models add a full stop.
        yield nothing_found
        return
    if started and (rest := numbering.finish()):
        yield rest
    text = numbering.renumber(text).strip()
    sources = {new: passages[number - 1] for number, new in numbering.given.items()}
    yield Answer(
        text,
        found.searches,
        sources=sources,
        web_question=found.web_question,
        files_in_part=found.files_in_part,
    )


def _search_knowledge(
    db: Connection,
    index: Index,
    models: Models,
    trace: Trace,
    assistant: Row,
    knowledge_base_ids: list[int],
    model: str,
    question: str,
) -> Search:
    """Search with the assistant's settings, and with keywords and translations if it uses them."""
    keywords = ""
    translations: list[str] = []
    languages = [name.strip() for name in assistant["languages"].split(",") if name.strip()]
    if assistant["find_keywords"] or languages:
        request = prompts.help_messages(question, assistant["find_keywords"], languages)
        reply = "".join(models.chat(model, request, {"temperature": 0}))
        keywords, translations = prompts.read_help(reply, languages)
    settings = _search_settings(assistant, get_default_models(db).get("rerank"))
    with trace.step("Search", "retriever", question) as step:
        found = search(
            db, index, models, knowledge_base_ids, question, settings, translations, keywords
        )
        step.output = [
            {"document": item.document_name, "score": round(item.score, 3), "text": item.text}
            for item in found.passages
        ]
    return found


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


def _system_prompt(assistant: Row, passages: list[Source], thorough: bool) -> str:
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
        thorough=assistant["thorough_prompt"] if thorough else None,
    )


def _search_settings(assistant: Row, default_rerank_model: str | None) -> Settings:
    rerank_model = assistant["rerank_model"] or default_rerank_model
    return Settings(
        threshold=assistant["threshold"] / 100,
        keyword_weight=assistant["keyword_weight"] / 100,
        candidates=assistant["candidates"],
        top_n=assistant["top_n"],
        rerank_model=rerank_model if assistant["rerank"] else None,
        files=read_filter(assistant["file_filter"], assistant["filter_missing"]),
    )


def parse_variables(text: str) -> dict[str, str]:
    """Read lines like "company = Acme"."""
    pairs = (line.partition("=") for line in text.splitlines() if line.strip())
    return {name.strip(): value.strip() for name, _, value in pairs}
