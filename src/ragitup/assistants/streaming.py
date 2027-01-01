"""Turns an answer into the lines that the chat script reads."""

import json
import logging
import secrets
from collections.abc import Callable, Iterator

from psycopg.errors import ForeignKeyViolation

from ragitup.assistants import store
from ragitup.assistants.answering import answer_model
from ragitup.assistants.comparing import Report
from ragitup.assistants.thorough import Searching
from ragitup.db import Connection, Database, Row
from ragitup.forms import FormError
from ragitup.providers.client import ProviderError
from ragitup.providers.store import model_label
from ragitup.retrieval.index import IndexUnavailable
from ragitup.web import templates
from ragitup.websearch.tavily import WebSearchError

logger = logging.getLogger(__name__)

NOT_AVAILABLE = "The assistant is not available right now. Try again later."
DELETED = "This assistant or conversation was deleted just now. Reload the page."
NO_WEB = "The web could not be searched. Turn web search off and ask again."


def answer_lines(
    database: Database, ask: Callable[[Connection], Iterator[str | Searching | Row]], public: bool
) -> Iterator[str]:
    """Yield one JSON object per line: searches, pieces of text, then the answer or an error.

    Public answers leave out links to the dashboard and the reasons for technical problems.
    """

    def lines(db: Connection) -> Iterator[str]:
        for item in ask(db):
            if isinstance(item, str):
                yield _line(text=item)
            elif isinstance(item, Searching):
                yield _line(searching=item.text)
            else:
                sources = store.list_citations(db, item["id"])
                context = {"message": item, "sources": sources, "public": public}
                html = templates.get_template("exchange.html").render(context)
                yield _line(html=html, conversation=item["token"])

    return _with_problems(database, lines, public)


def compared_lines(
    database: Database, assistant: Row, compare: Callable[[Connection], Iterator[Report]]
) -> Iterator[str]:
    """Yield one JSON object per line: pieces of each model's answer, then how it ended."""

    def lines(db: Connection) -> Iterator[str]:
        used = answer_model(db, assistant)
        for number, item in compare(db):
            if isinstance(item, str):
                yield _line(model=number, text=item)
                continue
            context = {
                "item": item,
                "name": model_label(db, item.model),
                "used": item.model == used,
                "id": secrets.token_hex(8),
            }
            html = templates.get_template("compared.html").render(context)
            yield _line(model=number, html=html)

    return _with_problems(database, lines, public=False)


def _with_problems(
    database: Database, lines: Callable[[Connection], Iterator[str]], public: bool
) -> Iterator[str]:
    """Yield the lines, and one with the error if something goes wrong."""
    try:
        # The request's own connection may be closed before the last line is sent.
        with database.connection() as db:
            yield from lines(db)
    except FormError as error:
        yield _line(error=str(error))
    except (ProviderError, IndexUnavailable) as error:
        # Not the provider's own words, which could repeat the question.
        logger.warning("A question could not be answered: %s", error.args[0])
        yield _line(error=NOT_AVAILABLE if public else str(error))
    except WebSearchError as error:
        logger.warning("The web could not be searched: %s", error)
        yield _line(error=NO_WEB if public else f"{NO_WEB} The reason: {error}")
    except ForeignKeyViolation:  # There is nothing left that the answer could be saved with.
        yield _line(error=DELETED)
    except Exception:
        logger.exception("A question could not be answered")
        yield _line(
            error=NOT_AVAILABLE if public else "Something unexpected went wrong. See the app's log."
        )


def _line(**values: str | int) -> str:
    return json.dumps(values) + "\n"
