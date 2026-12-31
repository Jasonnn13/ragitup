import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from functools import wraps

from pydantic import BaseModel

from ragitup.assistants import prompts, store
from ragitup.assistants.answering import Answer, Web, answer, parse_variables
from ragitup.assistants.attachments import AttachedFile, Upload, check_length, read_files
from ragitup.assistants.excerpts import are_long, with_vectors
from ragitup.assistants.looking import look_at, picture_model
from ragitup.assistants.thorough import Searching
from ragitup.db import Connection, Row
from ragitup.forms import (
    FormError,
    is_taken,
    optional_decimal,
    valid_languages,
    valid_name,
    valid_text,
    whole_number,
)
from ragitup.knowledge.filter_form import FilterForm
from ragitup.knowledge.service import Tools
from ragitup.knowledge.store import list_knowledge_bases
from ragitup.providers import service as providers
from ragitup.retrieval.filters import check_filter, read_filter
from ragitup.retrieval.search import search_settings
from ragitup.sharing import is_owner
from ragitup.tracing.models import RecordedModels
from ragitup.tracing.store import get_settings
from ragitup.tracing.trace import Trace
from ragitup.websearch.service import open_tavily

MAX_QUESTION = 2000
# Older questions are left out, so a long conversation does not get more and more expensive.
MAX_HISTORY = 6
MAX_LANGUAGES = 5
NO_FILES = "This assistant does not accept files."
# How many searches a builder can allow for a thorough answer. One would be a quick answer.
SEARCHES = (2, 10)
# Each answer holds a thread and up to two connections to the database. The pages need the rest.
MAX_ANSWERS = 20
TEXT_LIMITS = {
    "avatar": ("Picture", 16),
    "description": ("Description", 500),
    "greeting": ("Greeting", 1000),
    "purpose": ("Purpose", 2000),
    "tone": ("Tone", 500),
    "variables": ("Your own words", 5000),
    "system_prompt": ("Instructions", 20_000),
    "empty_reply": ("Reply when nothing is found", 1000),
    "thorough_prompt": ("Instructions for thorough answers", 5000),
}


_places = threading.BoundedSemaphore(MAX_ANSWERS)


class TooBusy(FormError):
    """So many answers are being written that another one would hold up everyone."""


class AssistantForm(BaseModel):
    """The fields as text. An unchecked box is empty, like everything a browser leaves out."""

    name: str = ""
    sharing: str = ""
    avatar: str = ""
    description: str = ""
    greeting: str = ""
    purpose: str = ""
    tone: str = ""
    knowledge: list[int] = []
    # One item for each condition on the labels of files.
    filter_label: list[str] = []
    filter_test: list[str] = []
    filter_value: list[str] = []
    filter_missing: str = ""
    llm: str = ""
    temperature: str = ""
    top_p: str = ""
    presence_penalty: str = ""
    frequency_penalty: str = ""
    system_prompt: str = ""
    variables: str = ""
    empty_reply: str = ""
    show_citations: str = ""
    multi_turn: str = ""
    allow_files: str = ""
    allow_web: str = ""
    find_keywords: str = ""
    languages: str = ""
    threshold: str = ""
    keyword_weight: str = ""
    candidates: str = ""
    top_n: str = ""
    rerank: str = ""
    rerank_model: str = ""
    allow_thorough: str = ""
    max_searches: str = ""
    thorough_prompt: str = ""
    filter_model: str = ""
    picture_model: str = ""


NEW = AssistantForm(
    greeting="Hello! What would you like to know?",
    tone="Friendly and clear",
    temperature="0.1",
    system_prompt=prompts.DEFAULT_PROMPT,
    empty_reply="I could not find an answer to that in my documents.",
    show_citations="on",
    multi_turn="on",
    threshold="20",
    keyword_weight="30",
    candidates="64",
    top_n="8",
    rerank="on",
    max_searches="5",
)


def form_of(db: Connection, assistant: Row) -> AssistantForm:
    boxes = {"show_citations", "multi_turn", "rerank", "find_keywords"}
    boxes |= {"allow_files", "allow_web", "allow_thorough", "filter_missing"}
    fields: dict[str, str | list[int] | list[str]] = {
        name: ("on" if value else "") if name in boxes else "" if value is None else str(value)
        for name, value in dict(assistant).items()
        if name != "id"
    }
    fields["sharing"] = "public" if assistant["is_public"] else "private"
    fields["knowledge"] = store.assigned_knowledge(db, assistant["id"])
    conditions = read_filter(assistant["file_filter"]).conditions
    fields["filter_label"] = [item.label for item in conditions]
    fields["filter_test"] = [item.test for item in conditions]
    fields["filter_value"] = [item.value for item in conditions]
    return AssistantForm.model_validate(fields)


def save(
    db: Connection, tools: Tools, account: Row, assistant: Row | None, form: AssistantForm
) -> int:
    """Check and save the settings of a new or existing assistant. Return its ID."""
    values = _checked(form)
    name = str(values["name"])
    if (assistant is None or name != assistant["name"]) and is_taken(
        name, store.list_assistants(db, account["id"]), assistant["id"] if assistant else None
    ):
        raise FormError("There is already an assistant with this name.")
    if assistant is None:
        values["owner_id"] = account["id"]
    if assistant is None or is_owner(assistant, account):
        values["is_public"] = form.sharing == "public"
    bases = {base["id"]: base for base in list_knowledge_bases(db, account["id"])}
    chosen = sorted(set(form.knowledge))
    if not chosen or not bases.keys() >= set(chosen):
        raise FormError("Choose at least one knowledge base.")
    files = FilterForm(form.filter_label, form.filter_test, form.filter_value, form.filter_missing)
    wanted = files.read()
    check_filter(db, chosen, wanted)
    values |= {"file_filter": wanted.text, "filter_missing": wanted.missing}
    private = [bases[base_id]["name"] for base_id in chosen if not bases[base_id]["is_public"]]
    # Someone else can open only what is public.
    if private and values.get("is_public", True):
        raise FormError(
            "A public assistant can only use public knowledge bases."
            f" These are private: {', '.join(private)}."
        )
    for field, model_type in (
        ("llm", "llm"),
        ("rerank_model", "rerank"),
        ("filter_model", "llm"),
        ("picture_model", "picture"),
    ):
        model = str(values[field])
        # A saved model is not checked again, so other settings can be saved while offline.
        if model and (assistant is None or model != assistant[field]):
            providers.open_saved(db, tools.vault, tools.http).require(model_type, model)
    return store.save_assistant(db, assistant["id"] if assistant else None, values, chosen)


def filter_problem(db: Connection, assistant: Row) -> str:
    """Tell why an assistant finds nothing, if a label that it needs was changed or deleted."""
    wanted = read_filter(assistant["file_filter"], assistant["filter_missing"])
    try:
        check_filter(db, store.assigned_knowledge(db, assistant["id"]), wanted)
    except FormError as error:
        return str(error)
    return ""


def save_keep_days(db: Connection, assistant_id: int, days: str) -> None:
    store.set_keep_days(db, assistant_id, whole_number("Days", days, 0, 3650))


def use_model(db: Connection, tools: Tools, assistant_id: int, model: str) -> None:
    """Let an assistant answer with this model from now on."""
    providers.open_saved(db, tools.vault, tools.http).require("llm", model)
    store.set_model(db, assistant_id, model)


def valid_question(question: str) -> str:
    question = question.strip()
    if not question or len(question) > MAX_QUESTION:
        raise FormError(f"Enter a question of 1 to {MAX_QUESTION:,} characters.")
    return question


@contextmanager
def _place() -> Iterator[None]:
    """Take one of the places for answers, or refuse at once if there is none."""
    if not _places.acquire(blocking=False):
        raise TooBusy("Many questions are being answered right now. Try again in a minute.")
    try:
        yield
    finally:
        _places.release()


def _in_a_place[**P, T](answering: Callable[P, Iterator[T]]) -> Callable[P, Iterator[T]]:
    @wraps(answering)
    def limited(*args: P.args, **kwargs: P.kwargs) -> Iterator[T]:
        with _place():
            yield from answering(*args, **kwargs)

    return limited


@_in_a_place
def ask(
    db: Connection,
    tools: Tools,
    started: int,
    assistant: Row,
    channel: str,
    conversation_id: int | None,
    question: str,
    history: list[prompts.Turn] | None = None,
    visitor: str = "",
    uploads: Sequence[Upload] = (),
    search_web: bool = False,
    thorough: bool = False,
) -> Iterator[str | Searching | Row]:
    """Answer and save a question. Yield pieces of the answer, then the saved message.

    A thorough answer first yields each search.

    Started is the generation of the data from before the conversation was looked up.
    History replaces the saved conversation, for programs that send it with each question.
    Visitor is a label for whoever asks. It is saved with a new conversation.
    Uploads are files attached to this question. The whole conversation uses their text,
    and what a model writes about their pictures.
    """
    question = valid_question(question)
    earlier = store.list_messages(db, conversation_id) if conversation_id else []
    store.check_generation(db, started)
    if not earlier:  # A bot does not notice when a conversation was deleted.
        conversation_id = None
    if uploads and not assistant["allow_files"]:
        raise FormError(NO_FILES)
    if thorough and not assistant["allow_thorough"]:
        raise FormError("This assistant gives only quick answers. Reload the page.")
    looks_with = picture_model(db, assistant)
    new_files = read_files(uploads, with_pictures=bool(looks_with))
    files = store.list_attached_files(db, conversation_id) if conversation_id else []
    if new_files:
        check_length(files + new_files)
    web = None
    if search_web:
        if not assistant["searches_web"]:
            raise FormError("This assistant does not search the web. Reload the page.")
        # Questions asked without the web stay here, also as part of a later one.
        asked = [message["web_question"] for message in earlier if message["web_question"]]
        web = Web(
            open_tavily(db, tools.vault, tools.http),
            asked[-MAX_HISTORY:] if assistant["multi_turn"] else [],
        )
    if history is None:
        history = [
            (message["question"], message["answer"])
            for message in earlier
            if not message["unanswered"]
        ]
    trace = Trace()
    trace.details["channel"] = channel
    # Not the conversation's token, with which a visitor could continue it.
    trace.conversation = _trace_name(conversation_id)
    # Read now, because the database is already closed when a visitor leaves early.
    langfuse = get_settings(db)
    try:
        with trace.step(assistant["name"], "chain", question) as whole:
            models = RecordedModels(db, tools.vault, tools.http, trace)
            seen = {
                number: look_at(models, looks_with, file, question)
                for number, file in enumerate(new_files)
                if file.picture
            }
            new_files = [seen.get(number, file) for number, file in enumerate(new_files)]
            base_ids = store.assigned_knowledge(db, assistant["id"])
            newly_long: list[AttachedFile] = []
            if are_long(files + new_files):
                model = store.search_model(db, base_ids)
                new_files = with_vectors(models, model, new_files)
                known = with_vectors(models, model, files)
                newly_long = [file for file in known if file not in files]
                files = known
            pieces = answer(
                db,
                tools.index,
                models,
                trace,
                assistant,
                base_ids,
                history[-MAX_HISTORY:],
                question,
                files + new_files,
                web,
                thorough,
                [text for file in seen.values() for text in file.passages],
            )
            # Closing ends every step before the trace is sent.
            with closing(pieces):
                for piece in pieces:
                    if not isinstance(piece, Answer):
                        yield piece
                        continue
                    message_id = store.add_message(
                        db,
                        started,
                        assistant["id"],
                        channel,
                        conversation_id,
                        question,
                        piece,
                        visitor,
                        new_files,
                        newly_long,
                    )
                    message = store.get_message(db, message_id)
                    whole.output = piece.text
                    trace.conversation = _trace_name(message["conversation_id"])
                    trace.details["unanswered"] = "yes" if piece.unanswered else "no"
                    yield message
    finally:
        if langfuse is not None:
            tools.tracer.send(langfuse, trace)


def _trace_name(conversation_id: int | None) -> str:
    return f"conversation-{conversation_id}" if conversation_id else ""


def _checked(form: AssistantForm) -> dict[str, store.Value]:
    values: dict[str, store.Value] = {"name": valid_name(form.name)}
    for field, (label, limit) in TEXT_LIMITS.items():
        values[field] = valid_text(label, getattr(form, field), limit)
    if not values["empty_reply"]:
        raise FormError("Enter a reply for when nothing is found.")
    _check_prompt(form.system_prompt, form.variables)
    settings = search_settings(
        form.threshold, form.keyword_weight, form.candidates, form.top_n, None
    )
    return values | {
        "llm": form.llm.strip(),
        "rerank_model": form.rerank_model.strip(),
        "rerank": bool(form.rerank),
        "temperature": optional_decimal("Temperature", form.temperature, 0, 2),
        "top_p": optional_decimal("Top P", form.top_p, 0, 1),
        "presence_penalty": optional_decimal("Presence penalty", form.presence_penalty, -2, 2),
        "frequency_penalty": optional_decimal("Frequency penalty", form.frequency_penalty, -2, 2),
        "show_citations": bool(form.show_citations),
        "multi_turn": bool(form.multi_turn),
        "allow_files": bool(form.allow_files),
        "allow_web": bool(form.allow_web),
        "allow_thorough": bool(form.allow_thorough),
        "max_searches": whole_number("Most searches", form.max_searches, *SEARCHES),
        "filter_model": form.filter_model.strip(),
        "picture_model": form.picture_model.strip(),
        "find_keywords": bool(form.find_keywords),
        "languages": valid_languages(form.languages, MAX_LANGUAGES),
        "threshold": int(form.threshold),
        "keyword_weight": int(form.keyword_weight),
        "candidates": settings.candidates,
        "top_n": settings.top_n,
    }


def _check_prompt(system_prompt: str, variables: str) -> None:
    for line in variables.splitlines():
        name = line.partition("=")[0].strip()
        if line.strip() and ("=" not in line or prompts.placeholders(f"{{{name}}}") != {name}):
            raise FormError(
                f"“{line.strip()}” must look like this: company = Acme."
                " The name can have small letters, digits and _."
            )
    own = set(parse_variables(variables))
    if taken := own & prompts.BUILT_IN:
        raise FormError(f"“{min(taken)}” is already used by RagItUp. Choose another name.")
    used = prompts.placeholders(system_prompt)
    if "knowledge" not in used:
        raise FormError("The instructions must contain {knowledge}, where the passages go.")
    if unknown := used - own - prompts.BUILT_IN:
        raise FormError(f"The instructions use {{{min(unknown)}}}, which is not defined.")
