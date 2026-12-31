"""Lets several answer models answer one question, so that a builder can choose one of them."""

import logging
import time
from collections.abc import Callable, Generator, Iterator, Sequence
from contextlib import closing
from dataclasses import dataclass
from queue import SimpleQueue
from threading import Event, Thread

from ragitup.assistants import store
from ragitup.assistants.answering import Answer, Found, find_passages, write_answer
from ragitup.assistants.places import in_a_place
from ragitup.assistants.service import valid_question
from ragitup.db import Connection, Row
from ragitup.forms import FormError
from ragitup.knowledge.service import Tools
from ragitup.providers import service as providers
from ragitup.providers.client import ProviderError, Tokens
from ragitup.providers.models import Models
from ragitup.tracing.trace import Trace

logger = logging.getLogger(__name__)

MAX_MODELS = 3


@dataclass(frozen=True)
class Compared:
    """How one model did. Without an answer, the problem says why."""

    model: str
    answer: Answer | None
    problem: str
    seconds: float
    tokens: Tokens


# A piece of an answer, or how it ended, with the number of its model.
Report = tuple[int, str | Compared]


@in_a_place
def compare(
    db: Connection, tools: Tools, assistant: Row, question: str, chosen: Sequence[str]
) -> Iterator[Report]:
    """Search once, then let all models answer at the same time. Nothing is saved.

    A model that fails or is slow does not stop the others.
    """
    question = valid_question(question)
    chosen = [model for model in chosen if model]
    if not 2 <= len(chosen) <= MAX_MODELS or len(set(chosen)) < len(chosen):
        raise FormError("Choose two or three different models.")
    models = providers.open_saved(db, tools.vault, tools.http)
    bases = store.assigned_knowledge(db, assistant["id"])
    found = _result(find_passages(db, tools.index, models, Trace(), assistant, bases, [], question))

    reports: SimpleQueue[Report] = SimpleQueue()
    left = Event()
    for number, model in enumerate(chosen):
        # These threads do not use the database. A daemon does not delay stopping the app.
        Thread(
            target=_write,
            args=(models, model, assistant, found, question, left),
            kwargs={"report": lambda item, number=number: reports.put((number, item))},
            daemon=True,
        ).start()
    try:
        waiting = len(chosen)
        while waiting:
            number, item = reports.get()
            waiting -= isinstance(item, Compared)
            yield number, item
    finally:
        left.set()


def _result(searching: Generator[object, None, Found]) -> Found:
    while True:
        try:
            next(searching)
        except StopIteration as end:
            found: Found = end.value
            return found


def _write(
    models: Models,
    model: str,
    assistant: Row,
    found: Found,
    question: str,
    left: Event,
    report: Callable[[str | Compared], None],
) -> None:
    """Report the pieces of one model's answer, then how it ended. Stop when the person left."""
    tokens = Tokens()
    answer = None
    problem = ""
    started = time.monotonic()
    try:
        pieces = write_answer(models, model, assistant, found, [], question, tokens=tokens)
        with closing(pieces):
            for piece in pieces:
                if left.is_set():
                    return
                if isinstance(piece, Answer):
                    answer = piece
                else:
                    report(piece)
    except ProviderError as error:
        problem = str(error)
    except Exception:
        logger.exception("A model could not be compared")
        problem = "Something unexpected went wrong. See the app's log."
    report(Compared(model, answer, problem, time.monotonic() - started, tokens))
