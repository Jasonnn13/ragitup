import time
from collections.abc import Iterator

import httpx

from ragitup.crypto import Vault
from ragitup.db import Connection
from ragitup.providers.client import Messages, Tokens
from ragitup.providers.models import LABELS, Models
from ragitup.tracing.trace import Trace


class RecordedModels(Models):
    """Records each request to a model as a step."""

    def __init__(self, db: Connection, vault: Vault, http: httpx.Client, trace: Trace) -> None:
        super().__init__(db, vault, http)
        self._trace = trace

    def embed(self, ref: str, texts: list[str], input_type: str) -> list[list[float]]:
        # A long attached file has hundreds of passages. The answer's step has those that count.
        sent = texts if input_type == "query" else f"{len(texts)} passages of an attached file"
        with self._trace.step(LABELS["embedding"], "embedding", sent, _model(ref)):
            return super().embed(ref, texts, input_type)

    def rerank(self, ref: str, question: str, texts: list[str]) -> list[float]:
        sent = {"question": question, "passages": texts}
        with self._trace.step(LABELS["rerank"], "span", sent, _model(ref)) as step:
            scores = super().rerank(ref, question, texts)
            step.output = scores
            return scores

    def chat(
        self,
        ref: str,
        messages: Messages,
        options: dict[str, float],
        tokens: Tokens | None = None,
    ) -> Iterator[str]:
        with self._trace.step(LABELS["llm"], "generation", messages, _model(ref), options) as step:
            text = ""
            for piece in super().chat(ref, messages, options, tokens):
                step.first_output = step.first_output or time.time_ns()
                text += piece
                step.output = text
                yield piece

    def look(self, ref: str, instructions: str, text: str, picture: bytes) -> Iterator[str]:
        sent = {"instructions": instructions, "text": text, "picture": "not recorded"}
        with self._trace.step(LABELS["picture"], "generation", sent, _model(ref)) as step:
            written = ""
            for piece in super().look(ref, instructions, text, picture):
                step.first_output = step.first_output or time.time_ns()
                written += piece
                step.output = written
                yield piece


def _model(ref: str) -> str:
    """Return the name without the connection, so Langfuse can find its price."""
    return ref.partition(":")[2]
