"""Chooses the passages of long attached files that fit a question.

Their vectors stay beside the files in the database, so no other search can find them.
"""

from array import array
from collections.abc import Sequence
from dataclasses import replace
from math import sqrt, sumprod

from ragitup.assistants.attachments import MAX_FILES, AttachedFile
from ragitup.providers.models import Models
from ragitup.retrieval.keywords import important_words, keyword_score

# Files of a conversation that are longer together are not used as a whole.
WHOLE_CHARACTERS = 50_000
# How much of longer files goes to the answer model with each question.
CHOSEN_CHARACTERS = 20_000


def are_long(files: Sequence[AttachedFile]) -> bool:
    return sum(len(text) for file in files for text in file.passages) > WHOLE_CHARACTERS


def with_vectors(models: Models, model: str, files: Sequence[AttachedFile]) -> list[AttachedFile]:
    """Return the files with a vector of this embedding model for each passage.

    A file that already has them is returned as it is.
    """
    return [
        file
        if file.embedding_model == model
        else replace(
            file,
            embedding_model=model,
            vectors=b"".join(
                array("f", vector).tobytes()
                for vector in models.embed(model, file.passages, "document")
            ),
        )
        for file in files
    ]


def choose_passages(
    models: Models, files: Sequence[AttachedFile], question: str, keyword_weight: float
) -> list[tuple[str, str]]:
    """Return the name of the file and the text of the best passages, in the order of the files.

    The files need vectors of the same embedding model. The newest files always keep their first
    passage, which says what they are about.
    """
    [wanted] = models.embed(files[0].embedding_model, [question], "query")
    words = important_words(question)
    weight = keyword_weight if words else 0.0
    scores: dict[tuple[int, int], float] = {}
    for number, file in enumerate(files):
        vectors = array("f", file.vectors)
        size = len(vectors) // len(file.passages)
        for place, text in enumerate(file.passages):
            meaning = _similarity(wanted, vectors[place * size : (place + 1) * size])
            keyword = keyword_score(words, text) if words else 0.0
            scores[number, place] = weight * keyword + (1 - weight) * meaning
    starts = [(number, 0) for number in range(len(files))][-MAX_FILES:]
    best = sorted(scores, key=lambda key: scores[key], reverse=True)
    chosen: set[tuple[int, int]] = set()
    left = CHOSEN_CHARACTERS
    for key in (*starts, *best):
        length = len(files[key[0]].passages[key[1]])
        if key not in chosen and length <= left:
            chosen.add(key)
            left -= length
    return [(files[number].name, files[number].passages[place]) for number, place in sorted(chosen)]


def _similarity(one: Sequence[float], other: Sequence[float]) -> float:
    lengths = sqrt(sumprod(one, one) * sumprod(other, other))
    return sumprod(one, other) / lengths if lengths else 0.0
