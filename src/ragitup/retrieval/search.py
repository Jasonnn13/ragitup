import sqlite3
from dataclasses import dataclass

from ragitup.forms import FormError, whole_number
from ragitup.providers.openrouter import OpenRouter
from ragitup.retrieval.index import Index
from ragitup.retrieval.keywords import important_words, keyword_score


@dataclass(frozen=True)
class Settings:
    threshold: float = 0.2
    keyword_weight: float = 0.3
    candidates: int = 64
    top_n: int = 8
    rerank_model: str | None = None


@dataclass(frozen=True)
class Passage:
    chunk_id: int
    document_id: int
    document_name: str
    text: str
    score: float
    keyword_score: float
    # From the rerank model if there is one, otherwise the vector similarity.
    meaning_score: float


def search_settings(
    threshold: str, keyword_weight: str, candidates: str, top_n: str, rerank_model: str | None
) -> Settings:
    """Check settings from a form, where shares are whole percentages."""
    settings = Settings(
        threshold=whole_number("Lowest score", threshold, 0, 100) / 100,
        keyword_weight=whole_number("Keyword weight", keyword_weight, 0, 100) / 100,
        candidates=whole_number("Passages to compare", candidates, 1, 256),
        top_n=whole_number("Passages to return", top_n, 1, 50),
        rerank_model=rerank_model,
    )
    if settings.top_n > settings.candidates:
        raise FormError("Compare at least as many passages as you return.")
    return settings


def search(
    db: sqlite3.Connection,
    index: Index,
    router: OpenRouter,
    knowledge_base_ids: list[int],
    question: str,
    settings: Settings,
) -> list[Passage]:
    """Find the passages that best match a question, best first."""
    vector_scores: dict[str, float] = {}
    for model, ids in _by_embedding_model(db, knowledge_base_ids).items():
        vector = router.embed(model, [question], "query")[0]
        vector_scores |= index.find(model, ids, question, vector, settings.candidates)

    words = important_words(question)
    # A question like "what is it?" has no important words, so only its meaning counts.
    weight = settings.keyword_weight if words else 0.0

    def passage(row: sqlite3.Row, meaning: float) -> Passage:
        meaning = min(max(meaning, 0.0), 1.0)
        keyword = keyword_score(words, row["text"]) if words else 0.0
        return Passage(
            chunk_id=row["id"],
            document_id=row["document_id"],
            document_name=row["name"],
            text=row["text"],
            score=weight * keyword + (1 - weight) * meaning,
            keyword_score=keyword,
            meaning_score=meaning,
        )

    rows = _current_chunks(db, knowledge_base_ids, list(vector_scores))
    found = {row["id"]: (row, passage(row, vector_scores[row["point_id"]])) for row in rows}
    best = sorted(found.values(), key=lambda item: item[1].score, reverse=True)
    best = best[: settings.candidates]
    passages = [item for _, item in best]
    if settings.rerank_model and passages:
        texts = [item.text for item in passages]
        scores = router.rerank(settings.rerank_model, question, texts)
        reranked = [passage(row, score) for (row, _), score in zip(best, scores, strict=True)]
        passages = sorted(reranked, key=lambda item: item.score, reverse=True)
    return [item for item in passages if item.score >= settings.threshold][: settings.top_n]


def _by_embedding_model(db: sqlite3.Connection, ids: list[int]) -> dict[str, list[int]]:
    groups: dict[str, list[int]] = {}
    query = f"SELECT id, embedding_model FROM knowledge_base WHERE id IN ({_marks(ids)})"  # noqa: S608
    for row in db.execute(query, ids):
        groups.setdefault(row["embedding_model"], []).append(row["id"])
    return groups


def _current_chunks(
    db: sqlite3.Connection, knowledge_base_ids: list[int], point_ids: list[str]
) -> list[sqlite3.Row]:
    """Keep only entries that SQLite still knows, so outdated ones in Qdrant are never shown."""
    query = (
        "SELECT chunk.id, chunk.point_id, chunk.text, document_id, document.name"  # noqa: S608
        " FROM chunk JOIN document ON document.id = document_id"
        f" WHERE enabled AND knowledge_base_id IN ({_marks(knowledge_base_ids)})"
        f" AND point_id IN ({_marks(point_ids)})"
    )
    return db.execute(query, [*knowledge_base_ids, *point_ids]).fetchall()


def _marks(values: list[int] | list[str]) -> str:
    """Return one placeholder per value. The values themselves never become part of the SQL."""
    return ", ".join("?" * len(values))
