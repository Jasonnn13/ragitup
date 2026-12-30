"""Turns an answer into the lines that the chat script reads."""

import json
import logging
from collections.abc import Callable, Iterator

from ragitup.assistants import store
from ragitup.assistants.thorough import Searching
from ragitup.db import Connection, Database, Row
from ragitup.forms import FormError
from ragitup.providers.client import ProviderError
from ragitup.retrieval.index import IndexUnavailable
from ragitup.web import templates
from ragitup.websearch.tavily import WebSearchError

logger = logging.getLogger(__name__)

NOT_AVAILABLE = "The assistant is not available right now. Try again later."
NO_WEB = "The web could not be searched. Turn web search off and ask again."


def answer_lines(
    database: Database, ask: Callable[[Connection], Iterator[str | Searching | Row]], public: bool
) -> Iterator[str]:
    """Yield one JSON object per line: searches, pieces of text, then the answer or an error.

    Public answers leave out links to the dashboard and the reasons for technical problems.
    """
    try:
        # The request's own connection may be closed before the last line is sent.
        with database.connection() as db:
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
    except FormError as error:
        yield _line(error=str(error))
    except (ProviderError, IndexUnavailable) as error:
        # Not the provider's own words, which could repeat the question.
        logger.warning("A question could not be answered: %s", error.args[0])
        yield _line(error=NOT_AVAILABLE if public else str(error))
    except WebSearchError as error:
        logger.warning("The web could not be searched: %s", error)
        yield _line(error=NO_WEB if public else f"{NO_WEB} The reason: {error}")
    except Exception:
        logger.exception("A question could not be answered")
        yield _line(
            error=NOT_AVAILABLE if public else "Something unexpected went wrong. See the app's log."
        )


def _line(**values: str) -> str:
    return json.dumps(values) + "\n"
