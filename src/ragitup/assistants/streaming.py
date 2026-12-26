"""Turns an answer into the lines that the chat script reads."""

import json
import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

from ragitup.assistants import store
from ragitup.db import connect
from ragitup.forms import FormError
from ragitup.providers.client import ProviderError
from ragitup.retrieval.index import IndexUnavailable
from ragitup.web import templates

logger = logging.getLogger(__name__)

NOT_AVAILABLE = "The assistant is not available right now. Try again later."


def answer_lines(
    database: Path, ask: Callable[[sqlite3.Connection], Iterator[str | sqlite3.Row]], public: bool
) -> Iterator[str]:
    """Yield one JSON object per line: pieces of text, then the finished answer or an error.

    Public answers leave out links to the dashboard and the reasons for technical problems.
    """
    # The request's own connection may be closed before the last line is sent.
    with closing(connect(database)) as db:
        try:
            for item in ask(db):
                if isinstance(item, str):
                    yield _line(text=item)
                else:
                    sources = store.list_citations(db, item["id"])
                    context = {"message": item, "sources": sources, "public": public}
                    html = templates.get_template("exchange.html").render(context)
                    yield _line(html=html, conversation=item["token"])
        except FormError as error:
            yield _line(error=str(error))
        except (ProviderError, IndexUnavailable) as error:
            # Not the provider's own words, which could repeat the question.
            logger.warning("A question could not be answered: %s", error.args[0])
            yield _line(error=NOT_AVAILABLE if public else str(error))
        except Exception:
            logger.exception("A question could not be answered")
            yield _line(
                error=NOT_AVAILABLE
                if public
                else "Something unexpected went wrong. See the app's log."
            )


def _line(**values: str) -> str:
    return json.dumps(values) + "\n"
