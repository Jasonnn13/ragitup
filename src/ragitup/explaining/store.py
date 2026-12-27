from psycopg.types.json import Jsonb

from ragitup.db import Connection
from ragitup.retrieval.search import Search


def save_search(
    db: Connection, search: Search, message_id: int | None = None, result_id: int | None = None
) -> None:
    """Keep what an answer was based on, in the caller's transaction."""
    compared = [
        (item.point_id, item.score, item.keyword_score, item.meaning_score)
        for item in search.compared
    ]
    db.execute(
        "INSERT INTO answer_search (message_id, result_id, question, threshold, candidates,"
        " top_n, newest_revision, compared) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            message_id,
            result_id,
            search.question,
            search.settings.threshold,
            search.settings.candidates,
            search.settings.top_n,
            search.newest_revision,
            Jsonb(compared),
        ),
    )
