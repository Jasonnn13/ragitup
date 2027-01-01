"""The search index in Qdrant. Only this module talks to Qdrant."""

import hashlib
import re
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import cast

from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

UPSERT_BATCH = 128
# The fields that Qdrant searches or filters by.
_FIELDS: dict[str, models.PayloadSchemaType | models.TextIndexParams] = {
    "knowledge_base_id": models.PayloadSchemaType.INTEGER,
    "document_id": models.PayloadSchemaType.INTEGER,
    "text": models.TextIndexParams(
        type=models.TextIndexType.TEXT,
        stemmer=models.SnowballParams(
            type=models.Snowball.SNOWBALL, language=models.SnowballLanguage.ENGLISH
        ),
        stopwords=models.Language.ENGLISH,
        scoring=True,
    ),
}


class IndexUnavailable(Exception):
    """Qdrant did not answer or refused a request. The message is shown on the page."""


class ModelChanged(IndexUnavailable):
    """The vectors do not fit those that were saved before. Trying again does not help."""

    def __init__(self) -> None:
        super().__init__(
            "The embedding model now gives vectors of another length, so it does not fit the files"
            " that it processed before. Use its earlier version, or add the files to a new"
            " knowledge base with another embedding model."
        )


@dataclass(frozen=True)
class Entry:
    point_id: str
    document_id: int
    text: str
    vector: list[float]
    # A small part of a passage, which only helps to find that passage.
    is_part: bool = False


@contextmanager
def _reported() -> Iterator[None]:
    try:
        yield
    except ResponseHandlingException as error:
        raise IndexUnavailable("The search service (Qdrant) is not responding.") from error
    except UnexpectedResponse as error:
        if error.status_code == 400 and b"dimension" in error.content:
            raise ModelChanged from error
        raise IndexUnavailable(
            f"The search service (Qdrant) refused a request (HTTP {error.status_code})."
        ) from error


class Index:
    def __init__(self, client: QdrantClient, prefix: str = "ragitup") -> None:
        self._client = client
        self._prefix = prefix
        self._creating = threading.Lock()

    def is_reachable(self) -> bool:
        try:
            with _reported():
                self._client.get_collections()
        except IndexUnavailable:
            return False
        return True

    def add(self, model: str, knowledge_base_id: int, entries: list[Entry]) -> None:
        if not entries:
            return
        points = [
            models.PointStruct(
                id=entry.point_id,
                vector=entry.vector,
                payload={
                    "knowledge_base_id": knowledge_base_id,
                    "document_id": entry.document_id,
                    "enabled": True,
                    "text": entry.text,
                }
                | ({"part": True} if entry.is_part else {}),
            )
            for entry in entries
        ]
        with _reported():
            self._create_collection(model, len(entries[0].vector))
            for start in range(0, len(points), UPSERT_BATCH):
                batch = points[start : start + UPSERT_BATCH]
                self._client.upsert(self._collection(model), batch, wait=True)

    def vectors(self, model: str, point_ids: Sequence[str]) -> dict[str, list[float]]:
        """Return the vectors of the entries that exist."""
        with _reported():
            if not self._client.collection_exists(self._collection(model)):
                return {}
            points = self._client.retrieve(
                self._collection(model), point_ids, with_payload=False, with_vectors=True
            )
        return {str(point.id): cast(list[float], point.vector) for point in points}

    def set_enabled(self, model: str, point_ids: list[str], enabled: bool) -> None:
        with _reported():
            self._client.set_payload(
                self._collection(model), {"enabled": enabled}, points=list(point_ids), wait=True
            )

    def remove_points(self, model: str, point_ids: list[str]) -> None:
        self._delete(model, models.PointIdsList(points=list(point_ids)))

    def remove_document(self, model: str, document_id: int, keep: list[str] | None = None) -> None:
        """Remove a document's entries, except the ones to keep."""
        kept: list[models.Condition] = [models.HasIdCondition(has_id=list(keep or []))]
        condition = models.Filter(must=[_equals("document_id", document_id)], must_not=kept)
        self._delete(model, models.FilterSelector(filter=condition))

    def remove_documents(self, model: str, document_ids: list[int]) -> None:
        condition = _one_of("document_id", document_ids)
        self._delete(model, models.FilterSelector(filter=models.Filter(must=[condition])))

    def remove_knowledge_base(self, model: str, knowledge_base_id: int) -> None:
        condition = models.Filter(must=[_equals("knowledge_base_id", knowledge_base_id)])
        self._delete(model, models.FilterSelector(filter=condition))

    def find(
        self,
        model: str,
        knowledge_base_ids: list[int],
        question: str,
        vector: list[float],
        limit: int,
        parts: bool = False,
        without: Sequence[int] = (),
        without_entries: Sequence[str] = (),
    ) -> dict[str, float]:
        """Return entries found by meaning or by keyword, with their vector similarity.

        They are either whole passages or parts, so many parts of one passage leave enough room.
        Entries of the documents in without are not found, nor those in without_entries.
        """
        is_part = models.FieldCondition(key="part", match=models.MatchValue(value=True))
        allowed = models.Filter(
            must=[
                _one_of("knowledge_base_id", knowledge_base_ids),
                models.FieldCondition(key="enabled", match=models.MatchValue(value=True)),
                *([is_part] if parts else []),
            ],
            must_not=[
                *([] if parts else [is_part]),
                *([_one_of("document_id", without)] if without else []),
                *([models.HasIdCondition(has_id=list(without_entries))] if without_entries else []),
            ],
        )
        name = self._collection(model)
        with _reported():
            if not self._client.collection_exists(name):
                return {}
            by_meaning = self._client.query_points(
                name, query=vector, query_filter=allowed, limit=limit, with_payload=False
            ).points
            by_keyword = self._client.query_points(
                name,
                query=models.TextQuery(text=question),
                using="text",
                query_filter=allowed,
                limit=limit,
                with_payload=False,
            ).points
            scores = {str(point.id): point.score for point in by_meaning}
            missing = [point.id for point in by_keyword if str(point.id) not in scores]
            if missing:
                only = models.Filter(must=[models.HasIdCondition(has_id=missing)])
                rest = self._client.query_points(
                    name, query=vector, query_filter=only, limit=len(missing), with_payload=False
                ).points
                scores |= {str(point.id): point.score for point in rest}
        return scores

    def _delete(self, model: str, selector: models.PointsSelector) -> None:
        with _reported():
            if self._client.collection_exists(self._collection(model)):
                self._client.delete(self._collection(model), selector, wait=True)

    def _collection(self, model: str) -> str:
        """One collection per embedding model, because vector sizes differ between models."""
        # The first connection was once the only one, so its collections do not name it.
        model = model.removeprefix("1:")
        readable = re.sub(r"[^a-z0-9]+", "-", model.lower())
        return f"{self._prefix}-{readable}-{hashlib.sha256(model.encode()).hexdigest()[:8]}"

    def _create_collection(self, model: str, vector_size: int) -> None:
        name = self._collection(model)
        with self._creating:
            if not self._client.collection_exists(name):
                self._client.create_collection(
                    name,
                    vectors_config=models.VectorParams(
                        size=vector_size, distance=models.Distance.COSINE
                    ),
                )
            # The app may have been stopped before all of them were created.
            made = self._client.get_collection(name).payload_schema
            for field, schema in _FIELDS.items():
                if field not in made:
                    self._client.create_payload_index(name, field, schema)


def _equals(field: str, value: int) -> models.Condition:
    return models.FieldCondition(key=field, match=models.MatchValue(value=value))


def _one_of(field: str, values: Sequence[int]) -> models.Condition:
    return models.FieldCondition(key=field, match=models.MatchAny(any=list(values)))
