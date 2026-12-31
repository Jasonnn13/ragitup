"""Limits how many people can wait for an answer model at the same time."""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import wraps

from ragitup.forms import FormError

# Each answer holds a thread and up to two connections to the database. The pages need the rest.
MAX_ANSWERS = 20
_places = threading.BoundedSemaphore(MAX_ANSWERS)


class TooBusy(FormError):
    """So many answers are being written that another one would hold up everyone."""


@contextmanager
def place() -> Iterator[None]:
    """Take one of the places for answers, or refuse at once if there is none."""
    if not _places.acquire(blocking=False):
        raise TooBusy("Many questions are being answered right now. Try again in a minute.")
    try:
        yield
    finally:
        _places.release()


def in_a_place[**P, T](answering: Callable[P, Iterator[T]]) -> Callable[P, Iterator[T]]:
    """Hold a place from the first piece of an answer to the last."""

    @wraps(answering)
    def limited(*args: P.args, **kwargs: P.kwargs) -> Iterator[T]:
        with place():
            yield from answering(*args, **kwargs)

    return limited
