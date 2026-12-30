from collections.abc import Sequence
from dataclasses import dataclass

from ragitup.db import Connection, Row, single
from ragitup.forms import FormError, whole_number
from ragitup.providers.models import Models
from ragitup.retrieval.filters import FileFilter
from ragitup.retrieval.index import Index
from ragitup.retrieval.keywords import important_words, keyword_score


@dataclass(frozen=True)
class Settings:
    threshold: float = 0.2
    keyword_weight: float = 0.3
    candidates: int = 64
    top_n: int = 8
    rerank_model: str | None = None
    files: FileFilter = FileFilter()


@dataclass(frozen=True)
class Passage:
    chunk_id: int
    # Changes with the text, unlike the chunk's own ID.
    point_id: str
    document_id: int
    document_name: str
    text: str
    score: float
    keyword_score: float
    # From the rerank model if there is one, otherwise the vector similarity.
    meaning_score: float


@dataclass(frozen=True)
class Search:
    # With its translations and keywords, if there are any, each on a line.
    question: str
    settings: Settings
    # Passages with a higher revision were added or changed after this search.
    newest_revision: int
    # Everything that was scored, best first.
    compared: list[Passage]
    # The point IDs of good passages that turned out not to help.
    left_out: frozenset[str] = frozenset()

    @property
    def passages(self) -> list[Passage]:
        """The passages that are good enough to use."""
        good = [item for item in self.compared if item.score >= self.settings.threshold]
        return [item for item in good[: self.settings.top_n] if item.point_id not in self.left_out]


def search_settings(
    threshold: str,
    keyword_weight: str,
    candidates: str,
    top_n: str,
    rerank_model: str | None,
    files: FileFilter = FileFilter(),  # noqa: B008
) -> Settings:
    """Check settings from a form, where shares are whole percentages."""
    settings = Settings(
        threshold=whole_number("Lowest score", threshold, 0, 100) / 100,
        keyword_weight=whole_number("Keyword weight", keyword_weight, 0, 100) / 100,
        candidates=whole_number("Passages to compare", candidates, 1, 256),
        top_n=whole_number("Passages to return", top_n, 1, 50),
        rerank_model=rerank_model,
        files=files,
    )
    if settings.top_n > settings.candidates:
        raise FormError("Compare at least as many passages as you return.")
    return settings


def search(
    db: Connection,
    index: Index,
    models: Models,
    knowledge_base_ids: list[int],
    question: str,
    settings: Settings,
    translations: Sequence[str] = (),
    keywords: str = "",
) -> Search:
    """Find the passages that best match a question.

    A passage only has to match the question, one of its translations or the keywords. The
    keywords are only compared with the words of a passage, not with its meaning.
    """
    questions = [question, *translations]
    newest = single(db, "SELECT coalesce(max(revision), 0) AS revision FROM chunk")["revision"]
    vector_scores: dict[str, float] = {}
    with_parts = _with_parts(db, knowledge_base_ids)
    off = _left_out(db, knowledge_base_ids, settings.files)
    for model, ids in _by_embedding_model(db, knowledge_base_ids).items():
        divided = [item for item in ids if item in with_parts]
        for text, vector in zip(questions, models.embed(model, questions, "query"), strict=True):
            wanted = f"{text} {keywords}".strip()
            near = index.find(model, ids, wanted, vector, settings.candidates, without=off)
            if divided:
                near |= index.find(
                    model, divided, wanted, vector, settings.candidates, parts=True, without=off
                )
            for point_id, score in near.items():
                vector_scores[point_id] = max(score, vector_scores.get(point_id, 0.0))

    word_sets = [found for text in (*questions, keywords) if (found := important_words(text))]
    # A question like "what is it?" has no important words, so only its meaning counts.
    weight = settings.keyword_weight if word_sets else 0.0

    def passage(row: Row, meaning: float) -> Passage:
        meaning = min(max(meaning, 0.0), 1.0)
        keyword = max((keyword_score(words, row["words"]) for words in word_sets), default=0.0)
        return Passage(
            chunk_id=row["id"],
            point_id=row["point_id"],
            document_id=row["document_id"],
            document_name=row["name"],
            text=row["text"],
            score=weight * keyword + (1 - weight) * meaning,
            keyword_score=keyword,
            meaning_score=meaning,
        )

    rows = _current_chunks(db, knowledge_base_ids, settings.files, list(vector_scores))
    # A passage is as close to the question as its closest part.
    best = _in_order(
        [(row, passage(row, max(vector_scores[found] for found in row["found"]))) for row in rows]
    )
    best = best[: settings.candidates]
    if settings.rerank_model and best:
        texts = [item.text for _, item in best]
        scores = models.rerank(settings.rerank_model, "\n".join(questions), texts)
        best = _in_order(
            [(row, passage(row, score)) for (row, _), score in zip(best, scores, strict=True)]
        )
    searched = "\n".join(filter(None, (*questions, keywords)))
    return Search(searched, settings, newest, [item for _, item in best])


def _in_order(found: list[tuple[Row, Passage]]) -> list[tuple[Row, Passage]]:
    """Put the best first. The priority of a knowledge base counts here, but not in the score.

    So it never turns a bad passage into one that is good enough.
    """
    return sorted(found, key=lambda item: item[1].score + item[0]["priority"] / 100, reverse=True)


def _by_embedding_model(db: Connection, ids: list[int]) -> dict[str, list[int]]:
    groups: dict[str, list[int]] = {}
    query = "SELECT id, embedding_model FROM knowledge_base WHERE id = ANY(%s)"
    for row in db.execute(query, (ids,)):
        groups.setdefault(row["embedding_model"], []).append(row["id"])
    return groups


def _with_parts(db: Connection, ids: list[int]) -> set[int]:
    """Return the knowledge bases with passages that are also searched in parts."""
    rows = db.execute(
        "SELECT id FROM knowledge_base WHERE id = ANY(%s) AND EXISTS (SELECT 1 FROM chunk_part"
        " JOIN chunk ON chunk.id = chunk_id JOIN document ON document.id = document_id"
        " WHERE knowledge_base_id = knowledge_base.id)",
        (ids,),
    )
    return {row["id"] for row in rows}


def _left_out(db: Connection, ids: list[int], files: FileFilter) -> list[int]:
    """Return the documents that search must ignore, so they do not take the place of others."""
    wanted, values = files.where()
    query = (
        "SELECT id FROM document WHERE knowledge_base_id = ANY(%(bases)s)"  # noqa: S608
        f" AND NOT (enabled AND {wanted})"
    )
    return [row["id"] for row in db.execute(query, values | {"bases": ids})]


def _current_chunks(
    db: Connection, knowledge_base_ids: list[int], files: FileFilter, point_ids: list[str]
) -> list[Row]:
    """Return the passages of the entries, each with the entries that were found.

    Only those that the database still knows count, so outdated ones are never shown.
    """
    # Checked again, because a file can be added or changed during the search.
    wanted, values = files.where()
    return db.execute(
        "WITH entry AS (SELECT id AS chunk_id, point_id FROM chunk"  # noqa: S608
        " UNION ALL SELECT chunk_id, point_id FROM chunk_part)"
        " SELECT chunk.id, chunk.point_id, chunk.text, document_id, document.name, priority,"
        # What the answer model wrote for a passage counts like its own words.
        " concat_ws(E'\\n', chunk.text, keywords, questions, summary) AS words,"
        " array_agg(entry.point_id) AS found"
        " FROM entry JOIN chunk ON chunk.id = chunk_id"
        " JOIN document ON document.id = document_id"
        " JOIN knowledge_base ON knowledge_base.id = knowledge_base_id"
        f" WHERE chunk.enabled AND document.enabled AND {wanted}"
        " AND document.knowledge_base_id = ANY(%(bases)s) AND entry.point_id = ANY(%(points)s)"
        " GROUP BY chunk.id, document.id, knowledge_base.id",
        values | {"bases": knowledge_base_ids, "points": point_ids},
    ).fetchall()
